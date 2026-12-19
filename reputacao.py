"""Aba Reputação (19/12/2026, pedido do dono): o funcionário olha todo dia se as lojas estão bem no Mercado Livre
(ML19, ML44) e na Shopee. SOMENTE LEITURA: nada é alterado nos marketplaces e nada é gravado.

Mercado Livre: `/users/me` → `seller_reputation` (cor da reputação = `level_id`, MercadoLíder = `power_seller_status`,
taxas de reclamações, atrasos no envio e cancelamentos). A cor que o próprio ML calcula é o "dentro ou fora".
Shopee: `/api/v2/account_health/get_shop_performance` (nota geral e cada métrica com a meta da Shopee) e, se o app
tiver acesso, `/api/v2/account_health/shop_penalty` (pontos de penalidade).
Não mostra valores em dinheiro nem volume de vendas (o dono não libera isso para os funcionários).
Cache de 10 min por loja para não gastar chamadas a cada clique; "Atualizar agora" ignora o cache.
"""
import threading
import time

import fontes
import shopee

CACHE_S = 600
_CACHE = {}
_LOCK = threading.Lock()

# Cor da reputação no ML (level_id) → situação na tela.
CORES_ML = {
    '5_green': ('ok', 'Verde'),
    '4_light_green': ('atencao', 'Verde-claro'),
    '3_yellow': ('problema', 'Amarela'),
    '2_orange': ('problema', 'Laranja'),
    '1_red': ('problema', 'Vermelha'),
}
LIDER = {'platinum': 'MercadoLíder Platinum', 'gold': 'MercadoLíder Gold', 'silver': 'MercadoLíder'}
METRICAS_ML = (('claims', 'Reclamações'), ('delayed_handling_time', 'Atrasos no envio'), ('cancellations', 'Cancelamentos por você'))

NOTA_SHOPEE = {1: ('problema', 'Ruim'), 2: ('atencao', 'Precisa melhorar'), 3: ('ok', 'Boa'), 4: ('ok', 'Excelente')}
TIPO_SHOPEE = {1: 'Envio', 2: 'Anúncios', 3: 'Atendimento'}
UNIDADE_SHOPEE = {1: '', 2: '%', 3: ' s', 4: ' dias', 5: ' h'}
ORDEM = {'problema': 0, 'atencao': 1, 'sem_dados': 2, 'ok': 3}


def _pct(rate):
    try:
        return round(float(rate) * 100, 2)
    except (TypeError, ValueError):
        return None


def ml_conta(conta):
    """Reputação de uma conta do ML. Erro de acesso vira situação 'sem_dados' com o motivo (nunca 'ok' em silêncio)."""
    try:
        tk = fontes.token(conta)
        eu = fontes._ml(tk, '/users/me')
    except Exception as exc:
        return {'loja': conta, 'plataforma': 'Mercado Livre', 'situacao': 'sem_dados', 'resumo': 'Não consegui ler agora',
                'motivo': str(exc)[:200], 'itens': []}
    rep = (eu or {}).get('seller_reputation') or {}
    situacao, cor = CORES_ML.get(rep.get('level_id'), ('atencao', 'Sem cor ainda'))
    itens = []
    for chave, nome in METRICAS_ML:
        m = ((rep.get('metrics') or {}).get(chave)) or {}
        pct = _pct(m.get('rate'))
        itens.append({'nome': nome, 'valor': None if pct is None else '%s%%' % str(pct).replace('.', ','),
                      'detalhe': ('%s no período (%s)' % (m.get('value'), m.get('period'))) if m.get('value') is not None else '',
                      'situacao': 'sem_dados' if pct is None else situacao})
    lider = LIDER.get(rep.get('power_seller_status'))
    return {'loja': conta, 'plataforma': 'Mercado Livre', 'situacao': situacao,
            'resumo': 'Reputação %s%s' % (cor, (' · ' + lider) if lider else ''), 'cor': rep.get('level_id'), 'itens': itens}


def _bate_meta(atual, meta):
    """True/False se o valor atual cumpre a meta da Shopee; None se não dá para saber."""
    try:
        a, v = float(atual), float((meta or {}).get('value'))
    except (TypeError, ValueError):
        return None
    comp = str((meta or {}).get('comparator') or '').strip()
    return {'<': a < v, '<=': a <= v, '>': a > v, '>=': a >= v, '=': a == v}.get(comp)


def shopee_loja():
    base = {'loja': 'SHOPEE', 'plataforma': 'Shopee', 'itens': []}
    if not shopee.configurado():
        return dict(base, situacao='sem_dados', resumo='Shopee não ligada neste painel', motivo='Faltam as variáveis EXP_SHOPEE_* no Render.')
    try:
        d = shopee.chamar('/api/v2/account_health/get_shop_performance') or {}
    except Exception as exc:
        return dict(base, situacao='sem_dados', resumo='Não consegui ler agora', motivo=str(exc)[:200])
    geral = d.get('overall_performance') or {}
    situacao, nota = NOTA_SHOPEE.get(geral.get('rating'), ('sem_dados', 'Sem nota'))
    itens = []
    for m in d.get('metric_list') or []:
        atual, meta = m.get('current_period'), m.get('target') or {}
        un = UNIDADE_SHOPEE.get(m.get('unit'), '')
        ok = _bate_meta(atual, meta)
        itens.append({'nome': '%s: %s' % (TIPO_SHOPEE.get(m.get('metric_type'), 'Métrica'), m.get('metric_name') or m.get('metric_id')),
                      'valor': None if atual is None else '%s%s' % (atual, un),
                      'detalhe': ('meta %s %s%s' % (meta.get('comparator'), meta.get('value'), un)) if meta.get('value') is not None else '',
                      'situacao': 'sem_dados' if ok is None else ('ok' if ok else 'problema')})
    if any(i['situacao'] == 'problema' for i in itens) and situacao == 'ok':
        situacao = 'atencao'
    try:
        pen = shopee.chamar('/api/v2/account_health/shop_penalty') or {}
        pontos = (pen.get('penalty_points') or {}).get('overall_penalty_points')
        if pontos is not None:
            itens.insert(0, {'nome': 'Pontos de penalidade', 'valor': str(pontos), 'detalhe': 'no trimestre',
                             'situacao': 'ok' if not pontos else 'problema'})
            if pontos and situacao == 'ok':
                situacao = 'atencao'
    except Exception:
        pass                                     # sem acesso à penalidade: a nota geral continua valendo
    return dict(base, situacao=situacao, resumo='Nota da loja: %s' % nota, itens=itens)


def _ler(chave, func, forcar):
    agora = time.time()
    with _LOCK:
        achado = _CACHE.get(chave)
        if achado and not forcar and agora - achado[0] < CACHE_S:
            return achado[1]
    r = func()
    r['lido_em'] = agora
    if r['situacao'] != 'sem_dados':
        with _LOCK:
            _CACHE[chave] = (agora, r)
    return r


def ler(forcar=False):
    lojas = [_ler(c, lambda c=c: ml_conta(c), forcar) for c in fontes.CONTAS] + [_ler('SHOPEE', shopee_loja, forcar)]
    for l in lojas:
        l['itens'].sort(key=lambda i: ORDEM.get(i['situacao'], 9))
    lojas.sort(key=lambda l: ORDEM.get(l['situacao'], 9))
    return {'lojas': lojas, 'precisam_atencao': sum(1 for l in lojas if l['situacao'] != 'ok'), 'somente_leitura': True}
