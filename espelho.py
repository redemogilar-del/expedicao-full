"""Cópia das vendas "a enviar" do Mercado Livre, guardada na memória do servidor (aba Vendas Mercado Livre).

Antes, cada busca relia no ML os pedidos de 30 dias e o envio de TODOS eles. Aqui a leitura completa acontece uma vez e, depois,
cada atualização relê a lista de pedidos pagos (é ela que diz quem entrou e quem foi cancelado) e só os envios que ainda não saíram:
envio já despachado ou do Full não volta a esperar despacho, então não é lido de novo.

Somente leitura no ML. Nada é gravado fora da memória: se o servidor reinicia ou dorme, a cópia é refeita do zero.
NÃO é registro de etapa nem prova de cancelamento: quem for emitir nota, imprimir ou bipar relê o pedido no ML.
"""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import fontes

log = logging.getLogger('espelho')
FUSO = timezone(timedelta(hours=-3))
DIAS = 30                    # mesma janela da busca da tela
PAGINA = 50
VALE_S = 300                 # cópia mais nova que isto não é relida
VENCE_S = 1800               # mais velha que isto não é mostrada: a tela espera a leitura nova
MINIMO_S = 20                # nem o "Atualizar agora" relê antes disto
ESPERA_ERRO_S = 60
_TRAVA = threading.Lock()
_CONTAS = {}


def _novo():
    return {'linhas': None, 'quando': 0.0, 'versao': 0, 'lendo': False, 'tentou': None, 'erro': '', 'feitos': 0, 'total': 0,
            'despachados': set(), 'envios': {}, 'packs': {}, 'guarda': {}}


def _estado(conta):
    return _CONTAS.setdefault(conta, _novo())


def limpar():
    """Esquece tudo (testes)."""
    with _TRAVA:
        _CONTAS.clear()


def _listar(tk, vendedor, hoje):
    """Todos os pedidos pagos da janela, sem repetir. Falha em qualquer página é falha da leitura (nunca lista pela metade)."""
    base = {'seller': vendedor, 'order.date_created.from': (hoje - timedelta(days=DIAS)).strftime('%Y-%m-%d') + 'T00:00:00.000-03:00',
            'order.date_created.to': hoje.strftime('%Y-%m-%d') + 'T23:59:59.999-03:00', 'order.status': 'paid', 'sort': 'date_asc', 'limit': PAGINA}

    def pagina(off):
        d = fontes._ml(tk, '/orders/search', dict(base, offset=off))
        if not isinstance(d, dict) or not isinstance(d.get('results'), list):
            raise fontes.FonteIndisponivel('O Mercado Livre respondeu os pedidos de um jeito inesperado.')
        return d
    pedidos = {}
    for _ in range(2):           # um cancelamento no meio da leitura empurra a lista e pode esconder um pedido: se faltou algum, lê de novo e junta
        primeira = pagina(0)
        total = int((primeira.get('paging') or {}).get('total') or 0)
        with ThreadPoolExecutor(max_workers=4) as ex:
            paginas = [primeira] + list(ex.map(pagina, range(PAGINA, total, PAGINA)))
        lidos = {str(p['id']): p for d in paginas for p in d['results'] if isinstance(p, dict) and p.get('id')}
        pedidos.update(lidos)
        if len(lidos) >= total:
            pedidos = lidos
            break
    return [p for p in pedidos.values() if str(p.get('status') or '') not in ('cancelled', 'invalid')]


def _conferir_packs(packs, pedidos):
    """Esquece os carrinhos que mudaram (o ML separou, cancelou ou trocou o envio de um pedido) e os que não foram lidos por inteiro."""
    vistos = {}
    for p in pedidos:
        if p.get('pack_id'):
            vistos.setdefault(str(p['pack_id']), {})[str(p['id'])] = str((p.get('shipping') or {}).get('id') or '')
    for k in list(packs):
        info, agora = packs[k], vistos.get(k)
        if not info or not info['completo'] or not agora or (agora != info['por_pedido'] if info['n'] > 1 else len(agora) != 1):
            del packs[k]


def _ler(conta, e):
    tk = fontes.token(conta)
    vendedor = fontes._vendedor(conta, tk)
    pedidos = _listar(tk, vendedor, datetime.now(FUSO))
    _conferir_packs(e['packs'], pedidos)
    envio = lambda p: str((p.get('shipping') or {}).get('id') or '')
    ler = [p for p in pedidos if envio(p) not in e['despachados']]
    e['despachados'] &= {envio(p) for p in pedidos}            # o que saiu da janela não precisa mais ser lembrado
    e['feitos'], e['total'] = 0, len(ler)

    def um(p):
        env = fontes._envio_do_pedido(tk, vendedor, p, True, cache=e['packs'], guarda=e['guarda'])
        if not env['status_envio'] and env['envio_id']:          # não consegui ler agora: fica com a última leitura boa, se houver
            env = e['envios'].get(str(p['id'])) or env
        with _TRAVA:
            e['feitos'] += 1
        return env
    with ThreadPoolExecutor(max_workers=10) as ex:
        envios = list(ex.map(um, ler))
    e['despachados'] |= {v['envio_id'] for v in envios if v.get('pular') and v['envio_id']}
    ativos = [(p, v) for p, v in zip(ler, envios) if not v.get('pular')]
    linhas = fontes._itens_dos_pedidos(conta, tk, [p for p, _ in ativos], [v for _, v in ativos], guarda=e['guarda'])
    e['envios'] = {str(p['id']): v for p, v in ativos}
    fontes.limpar_guarda(e['guarda'])
    return linhas


def _rodar(conta, e):
    try:
        linhas = _ler(conta, e)
        with _TRAVA:
            if linhas != e['linhas']:
                e['versao'] = time.time_ns()            # diferente a cada leitura e também depois de o servidor reiniciar
            e['linhas'], e['quando'], e['erro'] = linhas, time.time(), ''
    except Exception as exc:
        if not isinstance(exc, (RuntimeError, fontes.FonteIndisponivel)):
            log.exception('Falha ao atualizar a cópia das vendas %s', conta)
        with _TRAVA:
            e['erro'] = str(exc)[:200] if isinstance(exc, fontes.FonteIndisponivel) else 'Não consegui ler as vendas do Mercado Livre agora (%s).' % str(exc)[:80]
    finally:
        with _TRAVA:
            e['lendo'] = False


def _comecar(conta, e):
    threading.Thread(target=_rodar, args=(conta, e), name='espelho-' + conta, daemon=True).start()


def situacao(contas, forcar=False):
    """Situação da cópia de cada conta; começa em segundo plano a leitura do que está velho. Nunca espera o Mercado Livre."""
    saida, iniciar = {}, []
    with _TRAVA:
        for conta in contas:
            e, agora = _estado(conta), time.time()
            idade = agora - e['quando'] if e['linhas'] is not None else None
            descansou = e['tentou'] is None or agora - e['tentou'] > (MINIMO_S if forcar else ESPERA_ERRO_S)
            if not e['lendo'] and descansou and (idade is None or idade > (MINIMO_S if forcar else VALE_S)):
                e.update(lendo=True, tentou=agora, feitos=0, total=0)
                iniciar.append((conta, e))
            saida[conta] = {'pronto': idade is not None and idade <= VENCE_S, 'lendo': e['lendo'], 'feitos': e['feitos'], 'total': e['total'], 'erro': '' if e['lendo'] else e['erro'],
                            'quando': datetime.fromtimestamp(e['quando'], FUSO).strftime('%H:%M') if idade is not None else '', 'versao': str(e['versao'])}
    for conta, e in iniciar:
        _comecar(conta, e)
    return saida


def linhas(contas, etapa='todos', vence_ate=None, vence_apos=None, expira_ate=None, atraso_antes=None):
    """Linhas da cópia que entram na lista pedida (mesma regra da busca direta, `fontes._motivo_fora`)."""
    with _TRAVA:
        todas = [r for c in contas for r in (_estado(c)['linhas'] or [])]
    return [r for r in todas if not fontes._motivo_fora({'status_envio': r['status_envio'], 'substatus': r['substatus'], 'logistica': r['logistica'], 'limite': r['limite_envio'], 'limite_dt': r['limite_dt']},
                                                      etapa, vence_ate, vence_apos, expira_ate, atraso_antes)]


def esquecer_preco(conta, mlb):
    """O preço do anúncio foi alterado por aqui: na próxima atualização ele é lido de novo."""
    with _TRAVA:
        e = _CONTAS.get(conta)
    if e:
        e['guarda'].pop('preco ' + mlb, None)
