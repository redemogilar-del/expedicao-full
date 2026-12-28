import json
import os
import sys
import unittest
from unittest import mock

import test_perguntas
from test_perguntas import Base
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import aprendizado
import conhecimento
import fontes
import sugestao

ITEM = {'id': 'MLB100000001', 'seller_custom_field': 'GEO2', 'title': 'Manta Geotêxtil Drenante 160m2', 'status': 'active', 'price': 651.25, 'available_quantity': 999, 'condition': 'new',
        'attributes': [{'name': 'Gramatura', 'value_name': '150 g/m²'}, {'name': 'Marca', 'value_name': ''}], 'shipping': {'free_shipping': True}}


class BaseIA(Base):
    def setUp(self):
        super().setUp()
        p = mock.patch('sugestao.time.sleep')
        p.start()
        self.addCleanup(p.stop)
        self.chamadas, self.planilha_posts, self.memoria_ligada = [], [], True
        aprendizado._CACHE.clear()
        self.memoria = []
        p = mock.patch.object(fontes, '_sheets_post', self.sheets); p.start(); self.addCleanup(p.stop)
        original = self.f.ml

        def ml(tk, caminho, params=None):
            if caminho == '/items/MLB100000001':
                return ITEM
            if caminho == '/items/MLB100000001/description':
                return {'plain_text': 'Manta de 160 m².'}
            return original(tk, caminho, params)
        self.f.ml = ml
        p = mock.patch.object(fontes, '_ml', ml); p.start(); self.addCleanup(p.stop)
        self.planilha = {'geral': {'prompt': 'Você é um especialista técnico da Rede Mogilar.', 'regras': ['Nunca invente informações.'], 'respostas': ['FRETE\nO valor é calculado pelo Mercado Livre conforme o CEP.']},
                         'skus': {'GEO2': {'encontrado': True, 'familia': 'GEO', 'regras_especiais': 'Este SKU possui 160 m².', 'base_encontrada': True, 'base': [{'topico': 'O QUE É', 'texto': 'Manta geotêxtil.'}]}}}
        p = mock.patch.object(conhecimento, 'ler_guardado', lambda skus: {'geral': self.planilha['geral'], 'skus': {s: self.planilha['skus'].get(s, {'encontrado': False, 'familia': '', 'regras_especiais': '', 'base_encontrada': False, 'base': []}) for s in skus}}); p.start(); self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {'EXP_GEMINI_KEY': 'chave-de-teste'}); p.start(); self.addCleanup(p.stop)

    def sheets(self, corpo, **kw):
        if not self.memoria_ligada:
            raise fontes.FonteIndisponivel(kw['falta'])
        self.planilha_posts.append(corpo)
        return {'ok': True, 'linhas': list(self.memoria)}

    def ia(self, bruto):
        def falso(contexto, pergunta):
            self.chamadas.append((contexto, pergunta)); return bruto, 900
        p = mock.patch.object(sugestao, '_chamar_ia', falso); p.start(); self.addCleanup(p.stop)

    def sugerir(self, pergunta='111', conta='ML19'):
        return self.post('/api/perguntas/sugerir', {'conta': conta, 'pergunta': pergunta})


class TestSugerir(BaseIA):
    def test_devolve_rascunho_sem_enviar_nada(self):
        self.ia(json.dumps({'resposta': 'Olá! A gramatura é de 150 g/m². Qualquer dúvida, estamos à disposição.', 'falta': ''}))
        d = self.sugerir().get_json()
        self.assertTrue(d['ok'] and d['somente_leitura'])
        self.assertIn('150 g/m²', d['resposta'])
        self.assertEqual(self.f.posts, [])
        contexto, pergunta = self.chamadas[0]
        self.assertEqual(pergunta, 'qual a gramatura?')
        for trecho in ('Gramatura: 150 g/m²', '651.25', '999 unidades', 'Manta de 160 m²', 'Frete grátis: sim'):
            self.assertIn(trecho, contexto)
        self.assertNotIn('Marca', contexto)                       # atributo vazio fica de fora

    def test_conhecimento_da_planilha_vai_para_a_ia_na_ordem_certa(self):
        self.ia(json.dumps({'resposta': 'Olá! 160 m².', 'falta': ''}))
        self.sugerir()
        c = self.chamadas[0][0]
        for trecho in ('INSTRUÇÕES DO DONO DA LOJA:\nVocê é um especialista', '- Nunca invente informações.', 'RESPOSTAS PADRÃO', 'REGRAS ESPECIAIS DO SKU GEO2 (prioridade máxima):\nEste SKU possui 160 m²',
                       'BASE DE CONHECIMENTO DA FAMÍLIA GEO:\nO QUE É: Manta geotêxtil.'):
            self.assertIn(trecho, c)
        self.assertLess(c.index('REGRAS ESPECIAIS DO SKU'), c.index('BASE DE CONHECIMENTO DA FAMÍLIA'))

    def test_sku_fora_da_planilha_avisa(self):
        self.planilha['skus'] = {}
        self.ia(json.dumps({'resposta': 'Olá!', 'falta': ''}))
        d = self.sugerir().get_json()
        self.assertIn('não está na aba "Informações por sku"', ' '.join(d['avisos']))
        self.assertNotIn('REGRAS ESPECIAIS', self.chamadas[0][0])
        self.assertIn('INSTRUÇÕES DO DONO', self.chamadas[0][0])        # as regras gerais continuam valendo

    def test_planilha_ilegivel_avisa_e_segue_so_com_o_anuncio(self):
        def quebra(skus):
            raise fontes.FonteIndisponivel('Não consegui falar com a planilha de conhecimento agora.')
        self.ia(json.dumps({'resposta': 'Olá!', 'falta': ''}))
        with mock.patch.object(conhecimento, 'ler_guardado', quebra):
            d = self.sugerir().get_json()
        self.assertEqual(d['resposta'], 'Olá!')
        self.assertIn('planilha de conhecimento', ' '.join(d['avisos']))
        self.assertIn('usa só o anúncio', ' '.join(d['avisos']))

    def test_aceita_json_dentro_de_bloco_de_codigo(self):
        self.ia('```json\n{"resposta": "Olá! Sim.", "falta": ""}\n```')
        self.assertEqual(self.sugerir().get_json()['resposta'], 'Olá! Sim.')

    def test_sem_informacao_vem_vazio_e_diz_o_que_conferir(self):
        self.ia(json.dumps({'resposta': '', 'falta': 'Peso da embalagem não está no anúncio.'}))
        d = self.sugerir().get_json()
        self.assertEqual((d['resposta'], d['falta']), ('', 'Peso da embalagem não está no anúncio.'))

    def test_contato_na_resposta_e_barrado(self):
        for texto in ('Chame no WhatsApp (11) 91234-5678', 'Escreva para joao@loja.com', 'Veja em www.loja.com.br', 'Ligue 11912345678'):
            self.ia(json.dumps({'resposta': texto, 'falta': ''}))
            d = self.sugerir().get_json()
            self.assertEqual(d['resposta'], '', texto)
            self.assertIn('contato', d['falta'])

    def test_medidas_nao_viram_telefone(self):
        self.assertFalse(sugestao.tem_contato('Mede 160 m² de área, 2,5 mm de espessura e 150 g/m² de gramatura.'))

    def test_texto_longo_demais_e_barrado(self):
        self.ia(json.dumps({'resposta': 'a' * 2001, 'falta': ''}))
        self.assertEqual(self.sugerir().get_json()['resposta'], '')

    def test_resposta_da_ia_ilegivel_da_erro_claro(self):
        self.ia('desculpe, não sei')
        r = self.sugerir()
        self.assertEqual(r.status_code, 503)
        self.assertIn('formato', r.get_json()['error'])

    def test_sem_chave_explica_o_que_fazer(self):
        with mock.patch.dict(os.environ, {'EXP_GEMINI_KEY': ''}):
            r = self.sugerir()
        self.assertEqual(r.status_code, 503)
        self.assertIn('EXP_GEMINI_KEY', r.get_json()['error'])

    def test_ja_respondida_e_de_outra_conta_nao_chamam_a_ia(self):
        self.ia(json.dumps({'resposta': 'x', 'falta': ''}))
        self.assertEqual(self.sugerir('222').status_code, 400)
        self.assertEqual(self.sugerir('333').status_code, 400)
        self.assertEqual(self.chamadas, [])

    def test_entradas_invalidas(self):
        self.assertEqual(self.sugerir('abc').status_code, 400)
        self.assertEqual(self.sugerir(conta='X').status_code, 400)

    def test_anuncio_ilegivel_nao_chama_a_ia(self):
        self.ia(json.dumps({'resposta': 'x', 'falta': ''}))
        def quebra(tk, caminho, params=None):
            if caminho == '/items/MLB100000001':
                raise RuntimeError('HTTP 500')
            return self.f.ml(tk, caminho, params)
        with mock.patch.object(fontes, '_ml', quebra):
            r = self.sugerir()
        self.assertEqual(r.status_code, 503)
        self.assertEqual(self.chamadas, [])

    def test_login_obrigatorio(self):
        import app as app_mod
        self.assertEqual(app_mod.app.test_client().post('/api/perguntas/sugerir', json={}).status_code, 401)


def orient(texto, escopo='sku', chave='GEO2', ident='a' * 16):
    return {'id': ident, 'tipo': 'ORIENTACAO', 'escopo': escopo, 'chave': chave, 'texto': texto, 'pergunta': ''}


class TestAprendizado(BaseIA):
    OK = json.dumps({'resposta': 'Olá! Sim.', 'falta': ''})

    def orientar(self, texto='Não acompanha cola.', escopo='sku', **kw):
        return self.post('/api/perguntas/sugerir', dict({'conta': 'ML19', 'pergunta': '111', 'orientacao': texto, 'escopo': escopo}, **kw))

    def gravados(self):
        return [c['registro'] for c in self.planilha_posts if c['acao'] == 'ia_aprendizado_gravar']

    def test_orientacao_e_guardada_e_usada_na_proxima_pergunta(self):
        self.ia(self.OK)
        d = self.orientar(anterior='Olá! Vem com cola.').get_json()
        self.assertFalse(d['somente_leitura'])
        self.assertEqual((self.gravados()[0]['chave'], self.gravados()[0]['escopo'], self.gravados()[0]['texto']), ('GEO2', 'sku', 'Não acompanha cola.'))
        self.assertIn('Não acompanha cola.', self.chamadas[0][0])
        self.assertIn('Vem com cola.', self.chamadas[0][0])
        self.assertEqual(self.chamadas[0][0].count('Não acompanha cola.'), 1)
        self.assertEqual(self.f.posts, [])                                   # nada vai para o Mercado Livre
        d = self.sugerir().get_json()                                        # sem reler a planilha: já está na memória
        self.assertIn('- [SKU] Não acompanha cola.', self.chamadas[1][0])
        self.assertEqual([o['texto'] for o in d['orientacoes']], ['Não acompanha cola.'])

    def test_so_agora_nao_guarda(self):
        self.ia(self.OK)
        self.assertTrue(self.orientar(escopo='agora').get_json()['somente_leitura'])
        self.assertEqual(self.gravados(), [])
        self.assertIn('Não acompanha cola.', self.chamadas[0][0])

    def test_falha_da_ia_nao_perde_a_orientacao(self):
        def cai(c, p):
            raise fontes.FonteIndisponivel('A IA está sobrecarregada')
        with mock.patch.object(sugestao, '_chamar_ia', cai):
            r = self.orientar()
        self.assertEqual(len(self.gravados()), 1)
        self.assertIn('ficou guardada', r.get_json()['error'])

    def test_memoria_desligada_avisa_que_nao_guardou(self):
        self.memoria_ligada = False
        self.ia(self.OK)
        d = self.orientar().get_json()
        self.assertEqual(d['resposta'], 'Olá! Sim.')
        self.assertIsNone(d['guardada'])
        self.assertIn('NÃO ficou guardada', ' '.join(d['avisos']))
        self.assertIn('Não acompanha cola.', self.chamadas[0][0])

    def test_so_entra_o_que_vale_para_o_produto(self):
        self.memoria = [orient('outro produto', chave='TUBO_1', ident='1' * 16), orient('geral', 'geral', '', '2' * 16), orient('da família', 'familia', 'geo', '3' * 16), orient('sku disfarçado', 'sku', 'G£O2', '4' * 16)]
        self.ia(self.OK)
        self.assertEqual([o['texto'] for o in self.sugerir().get_json()['orientacoes']], ['sku disfarçado', 'da família', 'geral'])
        self.assertNotIn('outro produto', self.chamadas[0][0])

    def test_entradas_invalidas_nao_chamam_a_ia(self):
        self.ia(self.OK)
        self.assertEqual(self.orientar('x' * 601).status_code, 400)
        self.assertEqual(self.orientar(escopo='tudo').status_code, 400)
        self.assertEqual(self.post('/api/perguntas/esquecer', {'id': '../x'}).status_code, 400)
        self.assertEqual((self.chamadas, self.planilha_posts), ([], []))

    def test_historico_do_anuncio_vira_exemplo_so_se_parecido(self):
        def q(i, p, r, vendedor=99):
            return {'id': i, 'seller_id': vendedor, 'item_id': 'MLB100000001', 'status': 'ANSWERED', 'text': p, 'answer': {'text': r, 'status': 'ACTIVE'}}
        base = fontes._ml
        lista = [q(1, 'Qual a gramatura da manta?', 'São 150 g.'), q(2, 'Emite nota fiscal?', 'Sim, emitimos.'), q(3, 'gramatura?', 'de outro vendedor', 7)]
        self.ia(self.OK)
        with mock.patch.object(fontes, '_ml', lambda tk, c, p=None: {'questions': lista} if c == '/questions/search' else base(tk, c, p)):
            self.assertEqual(self.sugerir().get_json()['exemplos'], 1)
        c = self.chamadas[0][0]
        self.assertIn('R: São 150 g.', c)
        self.assertNotIn('emitimos', c)
        self.assertNotIn('outro vendedor', c)

    def test_continuacao_da_conversa_vai_junto(self):
        lista = [{'id': i, 'seller_id': 99, 'item_id': 'MLB100000001', 'status': 'ANSWERED', 'text': p, 'from': {'id': quem}, 'answer': {'text': r, 'status': 'ACTIVE'}}
                 for i, p, r, quem in ((1, 'É tecido?', 'É uma manta grossa.', 501), (2, 'Outro assunto', 'Nada a ver.', 9))]
        base = fontes._ml
        self.ia(self.OK)
        with mock.patch.object(fontes, '_ml', lambda tk, c, p=None: {'questions': lista} if c == '/questions/search' else base(tk, c, p)):
            d = self.sugerir().get_json()
        self.assertIn('CONVERSA ANTERIOR COM ESTE MESMO CLIENTE', self.chamadas[0][0])
        self.assertIn('R: É uma manta grossa.', self.chamadas[0][0])
        self.assertNotIn('Nada a ver.', self.chamadas[0][0])
        self.assertEqual(d['item']['sku'], 'GEO2')

    def test_aprende_com_a_resposta_publicada(self):
        self.f.questoes['111'].update(status='ANSWERED', answer={'text': 'Olá! 150 g/m².', 'status': 'ACTIVE'})
        for rascunho, origem in (('Olá!  150 g/m².', 'IA_SEM_MUDANCA'), ('Olá! 200 g.', 'IA_EDITADA'), ('', 'MANUAL')):
            d = self.post('/api/perguntas/aprender', {'conta': 'ML19', 'pergunta': '111', 'rascunho': rascunho}).get_json()
            self.assertEqual(d['origem'], origem)
            self.assertEqual(self.gravados()[-1]['texto'], 'Olá! 150 g/m².')       # a publicada, nunca a da tela
        self.assertEqual(len({r['id'] for r in self.gravados()}), 1)              # repetir atualiza a mesma linha

    def test_nao_aprende_com_pergunta_sem_resposta_ou_de_outra_conta(self):
        for pid in ('111', '333'):
            self.assertEqual(self.post('/api/perguntas/aprender', {'conta': 'ML19', 'pergunta': pid}).status_code, 400)
        self.assertEqual(self.gravados(), [])

    def test_esquecer_e_placar(self):
        self.memoria = [orient('x'), {'id': 'b' * 16, 'tipo': 'RESPOSTA', 'texto': 'r', 'origem': 'IA_SEM_MUDANCA'}, {'id': 'c' * 16, 'tipo': 'RESPOSTA', 'texto': 'r', 'origem': 'IA_EDITADA'}]
        d = self.post('/api/perguntas/aprendizado', {}).get_json()
        self.assertEqual((d['orientacoes'], d['rascunhos_usados'], d['sem_mudanca']), (1, 2, 1))
        self.assertTrue(self.post('/api/perguntas/esquecer', {'id': 'a' * 16}).get_json()['ok'])
        self.assertEqual(self.post('/api/perguntas/aprendizado', {}).get_json()['orientacoes'], 0)


class TestContexto(BaseIA):
    def test_sku_da_variacao_e_pedido_e_o_da_pergunta_vem_primeiro(self):
        pedidos = []
        item = dict(ITEM, seller_custom_field=None, variations=[
            {'id': i, 'available_quantity': i, 'attribute_combinations': [{'name': 'Cor', 'value_name': cor}], 'attributes': [{'id': 'SELLER_SKU', 'value_name': 'TINTA_%s' % cor}]} for i, cor in enumerate(('Azul', 'Verde', 'Palha') + tuple('C%d' % n for n in range(20)))])
        base = fontes._ml
        def ml(tk, c, p=None):
            if c == '/items/MLB100000001':
                pedidos.append(p); return item
            return base(tk, c, p)
        self.f.questoes['111']['text'] = 'tem na cor palha?'
        self.ia(json.dumps({'resposta': 'Olá! Sim.', 'falta': ''}))
        with mock.patch.object(fontes, '_ml', ml), mock.patch.object(conhecimento, 'ler_guardado', side_effect=conhecimento.ler_guardado) as ler:
            self.sugerir()
        self.assertEqual(pedidos[0]['include_attributes'], 'all')
        self.assertEqual(ler.call_args.args[0][0], 'TINTA_Palha')
        self.assertEqual(len(ler.call_args.args[0]), 10)
        self.assertIn('Cor: C19 | SKU TINTA_C19', self.chamadas[0][0])        # nenhuma variação some

    def test_base_da_familia_vai_uma_vez_so_e_o_longo_e_cortado_pela_pergunta(self):
        base = [{'topico': 'O QUE É', 'texto': 'Manta.'}] + [{'topico': 'TÓPICO %d' % i, 'texto': 'x' * 1400} for i in range(6)] + [{'topico': 'ESPESSURA', 'texto': '2 mm'}]
        sku = {'encontrado': True, 'familia': 'GEO', 'regras_especiais': 'Mesma regra.', 'base_encontrada': True, 'base': base}
        t = conhecimento.para_prompt({'geral': {'prompt': '', 'regras': [], 'respostas': []}, 'skus': {'A': sku, 'B': sku}}, 'qual a espessura?')
        self.assertEqual((t.count('Mesma regra.'), t.count('O QUE É'), t.count('ESPESSURA')), (1, 1, 1))
        self.assertIn('REGRAS ESPECIAIS DO SKU A, B', t)
        self.assertIn('omitidos', t)
        self.assertLess(len(t), 6500)


class TestChamadaIA(unittest.TestCase):
    def _chamar(self, status=200, corpo=None, texto=''):
        resp = mock.Mock(status_code=status, ok=status < 400, text=texto, json=lambda: corpo or {})
        with mock.patch.dict(os.environ, {'EXP_GEMINI_KEY': 'k'}), mock.patch.object(sugestao.requests, 'post', return_value=resp) as p:
            try:
                return sugestao._chamar_ia('ctx', 'pergunta')[0], p
            except fontes.FonteIndisponivel as exc:
                return str(exc), p

    def test_envia_chave_no_cabecalho_modelo_e_pergunta_delimitada(self):
        texto, p = self._chamar(corpo={'candidates': [{'content': {'parts': [{'text': '{"resposta":"a","falta":""}'}]}}]})
        self.assertEqual(texto, '{"resposta":"a","falta":""}')
        self.assertEqual(p.call_args.args[0], sugestao.URL_IA % sugestao.MODELO_PADRAO)
        self.assertNotIn('key=', p.call_args.args[0])                       # a chave não vai no endereço
        kw = p.call_args.kwargs
        self.assertEqual(kw['headers']['x-goog-api-key'], 'k')
        self.assertEqual(kw['json']['generationConfig']['responseMimeType'], 'application/json')
        self.assertIn('<pergunta_do_cliente>\npergunta\n</pergunta_do_cliente>', kw['json']['contents'][0]['parts'][0]['text'])
        self.assertIn('RASCUNHOS', kw['json']['systemInstruction']['parts'][0]['text'])

        g = kw['json']['generationConfig']
        self.assertEqual(g['thinkingConfig'], {'thinkingLevel': 'low'})
        self.assertGreaterEqual(g['maxOutputTokens'], 4096)                 # o pensamento conta no limite

    def test_modelo_sem_nivel_de_pensamento_tenta_sem(self):
        ruim = mock.Mock(status_code=400, ok=False, text='Unknown name "thinkingConfig"')
        boa = mock.Mock(status_code=200, ok=True, json=lambda: {'candidates': [{'content': {'parts': [{'text': 'x'}]}}], 'usageMetadata': {'totalTokenCount': 812}})
        with mock.patch.dict(os.environ, {'EXP_GEMINI_KEY': 'k'}), mock.patch.object(sugestao.requests, 'post', side_effect=[ruim, boa]):
            self.assertEqual(sugestao._chamar_ia('c', 'p'), ('x', 812))

    def test_resposta_cortada_avisa(self):
        self.assertIn('cortada', self._chamar(corpo={'candidates': [{'finishReason': 'MAX_TOKENS', 'content': {'parts': [{'text': '{"resp'}]}}]})[0])

    def test_modelo_pode_ser_trocado_pelo_ambiente(self):
        resp = mock.Mock(status_code=200, ok=True, json=lambda: {'candidates': [{'content': {'parts': [{'text': 'x'}]}}]})
        with mock.patch.dict(os.environ, {'EXP_GEMINI_KEY': 'k', 'EXP_IA_MODELO': 'gemini-novo'}), mock.patch.object(sugestao.requests, 'post', return_value=resp) as p:
            sugestao._chamar_ia('c', 'p')
        self.assertTrue(p.call_args.args[0].endswith('/gemini-novo:generateContent'))
        with mock.patch.dict(os.environ, {'EXP_GEMINI_KEY': 'k', 'EXP_IA_MODELO': 'a/b?x'}):
            with self.assertRaises(fontes.FonteIndisponivel):
                sugestao._chamar_ia('c', 'p')

    def test_modelo_sobrecarregado_passa_para_o_reserva(self):
        cheio = mock.Mock(status_code=503, ok=False, text='overloaded')
        boa = mock.Mock(status_code=200, ok=True, json=lambda: {'candidates': [{'content': {'parts': [{'text': 'x'}]}}]})
        with mock.patch.dict(os.environ, {'EXP_GEMINI_KEY': 'k'}), mock.patch.object(sugestao.requests, 'post', side_effect=[cheio, cheio, boa]) as p:
            self.assertEqual(sugestao._chamar_ia('c', 'p')[0], 'x')
        self.assertTrue(p.call_args.args[0].endswith('/%s:generateContent' % sugestao.MODELOS_RESERVA[0]))

    def test_erros_explicam_o_que_fazer(self):
        self.assertIn('recusou a chave', self._chamar(status=400, texto='API key not valid')[0])
        self.assertIn('EXP_IA_MODELO', self._chamar(status=404)[0])
        self.assertIn('HTTP 503', self._chamar(status=503)[0])
        self.assertIn('à mão', self._chamar(corpo={'promptFeedback': {'blockReason': 'SAFETY'}})[0])
        self.assertIn('não devolveu texto', self._chamar(corpo={'candidates': []})[0])


if __name__ == '__main__':
    unittest.main()
