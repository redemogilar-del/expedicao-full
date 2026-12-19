import os
import sys
import unittest
from unittest import mock

import test_skus          # define as variáveis EXP_* de teste
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import app as app_mod
import fontes
import reputacao
import shopee


def rep(level, claims=0.004, power=None):
    return {'id': 1, 'seller_reputation': {'level_id': level, 'power_seller_status': power, 'metrics': {
        'claims': {'period': '60 days', 'rate': claims, 'value': 3}, 'delayed_handling_time': {'period': '60 days', 'rate': 0.02, 'value': 5},
        'cancellations': {'period': '60 days', 'rate': 0, 'value': 0}, 'sales': {'period': '60 days', 'completed': 999}}}}


class TestReputacao(unittest.TestCase):
    def setUp(self):
        reputacao._CACHE.clear()
        self.cli = app_mod.app.test_client()
        with self.cli.session_transaction() as s:
            s['ok'] = True

    def _ml(self, por_conta):
        tokens = {'ML19': 't19', 'ML44': 't44'}
        return (mock.patch.object(fontes, 'token', side_effect=lambda c: tokens[c]),
                mock.patch.object(fontes, '_ml', side_effect=lambda tk, caminho, params=None: por_conta[tk]))

    def test_ordem_e_sem_volume_de_vendas(self):
        a, b = self._ml({'t19': rep('5_green', power='gold'), 't44': rep('3_yellow', claims=0.03)})
        perf = {'overall_performance': {'rating': 3}, 'metric_list': [
            {'metric_type': 1, 'metric_name': 'Taxa de atraso', 'current_period': 4.0, 'unit': 2, 'target': {'value': 10, 'comparator': '<'}},
            {'metric_type': 3, 'metric_name': 'Taxa de resposta do chat', 'current_period': 60, 'unit': 2, 'target': {'value': 70, 'comparator': '>='}}]}
        chamar = lambda caminho, **k: perf if 'performance' in caminho else {'penalty_points': {'overall_penalty_points': 0}}
        with a, b, mock.patch.object(shopee, 'configurado', return_value=True), mock.patch.object(shopee, 'chamar', side_effect=chamar):
            r = self.cli.post('/api/reputacao/ler', json={}).get_json()
        self.assertTrue(r['ok']); self.assertTrue(r['somente_leitura'])
        self.assertEqual([l['loja'] for l in r['lojas']], ['ML44', 'SHOPEE', 'ML19'])     # problema, atenção, ok
        self.assertEqual(r['precisam_atencao'], 2)
        self.assertIn('Amarela', r['lojas'][0]['resumo']); self.assertIn('Gold', r['lojas'][2]['resumo'])
        self.assertEqual(r['lojas'][0]['itens'][0]['valor'], '3,0%')
        self.assertNotIn('999', str(r))                      # volume de vendas não aparece
        shp = r['lojas'][1]
        self.assertEqual(shp['itens'][0]['situacao'], 'problema')   # chat abaixo da meta vem primeiro
        self.assertEqual(shp['situacao'], 'atencao')

    def test_falha_nunca_vira_ok(self):
        a = mock.patch.object(fontes, 'token', side_effect=fontes.FonteIndisponivel('sem acesso'))
        with a, mock.patch.object(shopee, 'configurado', return_value=False):
            r = self.cli.post('/api/reputacao/ler', json={}).get_json()
        self.assertTrue(all(l['situacao'] == 'sem_dados' for l in r['lojas']))
        self.assertEqual(r['precisam_atencao'], 3)
        self.assertEqual(reputacao._CACHE, {})               # falha não fica no cache

    def test_cache_e_atualizar_agora(self):
        a, b = self._ml({'t19': rep('5_green'), 't44': rep('5_green')})
        with a, b as m, mock.patch.object(shopee, 'configurado', return_value=False):
            self.cli.post('/api/reputacao/ler', json={}); n = m.call_count
            self.cli.post('/api/reputacao/ler', json={}); self.assertEqual(m.call_count, n)
            self.cli.post('/api/reputacao/ler', json={'forcar': True}); self.assertEqual(m.call_count, 2 * n)

    def test_pagina_e_login(self):
        self.assertEqual(self.cli.get('/reputacao').status_code, 200)
        anon = app_mod.app.test_client()
        self.assertEqual(anon.post('/api/reputacao/ler', json={}).status_code, 401)


if __name__ == '__main__':
    unittest.main()
