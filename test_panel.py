import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import panel


class PanelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        cfg = (panel.ROOT / 'configuracion.example.json').read_text(encoding='utf-8')
        (self.root / 'configuracion.json').write_text(cfg, encoding='utf-8')
        switch = patch.object(panel, 'ROOT', self.root)
        switch.start()
        self.addCleanup(switch.stop)
        self.env = self.root / '.env'
        self.env.write_text(
            'MYSQL_REMOTO_HOST=192.0.2.1\nMYSQL_REMOTO_USUARIO=demo\n'
            'MYSQL_REMOTO_PASSWORD="demo#=$123"\n'
            'MYSQL_LOCAL_USUARIO=local\nMYSQL_LOCAL_PASSWORD=\n', encoding='utf-8')
        self.app = panel.Panel()

    def test_defaults(self):
        state = self.app.state()
        self.assertEqual(state['configuracion']['hostRemoto'], '192.0.2.1')
        self.assertEqual(self.app.default_local, ('local', ''))
        self.assertTrue(state['configuracion']['localSinContrasena'])
        self.assertEqual(self.app.default_remote, ('demo', 'demo#=$123'))
        self.assertNotIn('demo#=$123', json.dumps(state))
        self.assertIsNone(state['bases']['remota'])

    def test_local_password_indicator(self):
        self.app.default_local = ('local', 'clave-de-prueba')
        state = self.app.state()
        self.assertFalse(state['configuracion']['localSinContrasena'])
        self.assertNotIn('clave-de-prueba', json.dumps(state))
        self.app.default_local = None
        self.assertFalse(self.app.state()['configuracion']['localSinContrasena'])

    def test_saved_account_is_bound_to_host(self):
        with patch.object(self.app, 'query_databases') as query:
            for host in ['192.0.2.9', '192.0.2.1:3306', '', '--help']:
                with self.assertRaises(ValueError):
                    self.app.connect_mysql('remota', host=host)
            query.assert_not_called()

    def test_manual_download_uses_verified_ip(self):
        other = '192.0.2.9'
        with patch.object(self.app, 'query_databases', return_value=['ventas']) as query:
            self.app.connect_mysql('remota', {'usuario': 'otro', 'contrasena': 'temporal'}, other)
            query.assert_called_once_with(('otro', 'temporal'), True, other)
        data = dict(accion='descargar', carpeta=str(self.app.folder), base='ventas')
        with patch.object(self.app, 'check_vpn') as vpn, patch('panel.shutil.which', side_effect=lambda arg: arg):
            cmd = self.app.command(data)
            vpn.assert_called_once_with(other)
            self.assertEqual(cmd[cmd.index('-ServidorRemoto') + 1], other)
            self.assertNotIn('temporal', ' '.join(cmd))
            with self.assertRaises(ValueError):
                self.app.command(dict(data, base='otra'))

    def test_failed_login_clears_list(self):
        with patch.object(self.app, 'query_databases', side_effect=[['ventas'], ValueError('fallo')]):
            self.app.connect_mysql('remota')
            with self.assertRaises(ValueError):
                self.app.connect_mysql('remota')
        self.assertIsNone(self.app.databases['remota'])
        self.assertIsNone(self.app.remote_credentials)

    def test_profile_mismatch(self):
        ficha = self.root / 'acceso.txt'
        ficha.write_text('Servidor (host): 192.0.2.9\nPuerto: 3306\nUsuario: a\nContraseña: b\n', encoding='utf-8')
        with patch.object(self.app, 'access_file', return_value=ficha):
            with self.assertRaises(ValueError):
                self.app.read_access_file()

    def test_temporary_options_cleaned_on_failure(self):
        with self.assertRaises(RuntimeError):
            with panel.mysql_options(self.app.default_local) as (options, env):
                self.assertTrue(options.is_file())
                self.assertIn('MYSQL_TEST_LOGIN_FILE', env)
                raise RuntimeError('fallo')
        self.assertFalse(options.parent.exists())


if __name__ == '__main__':
    unittest.main()
