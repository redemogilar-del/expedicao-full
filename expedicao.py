"""Aba Expedição ML: nota fiscal, etiqueta e bipe, com o Mercado Livre relido na hora em cada passo. Sem Flask.

Cada ação relê o envio e TODOS os pedidos dele no ML (nunca usa a lista da tela nem cópia guardada). Se algum pedido não puder
ser lido, a ação não acontece: "não consegui conferir" nunca vira "pode enviar". Quem impede repetição é o `registro` (banco).

Escritas no ML: `emitir_nota` (POST /users/{vendedor}/invoices/orders, emissor do próprio ML). Baixar a etiqueta
(`/shipment_labels`) faz o ML marcar o envio como impresso.
"""
import io
import json
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor

import requests

import etiquetas
import fontes
import registro

CONFIRMA_NOTA = 'EMITIR_NOTA'
MAX_NOTAS = 5               # por chamada (a tela manda em lotes)
MAX_IMPRIMIR = 40           # o ML aceita 50 por arquivo; 40 cabe nos 60 s do servidor
MAX_CONFERIR = 20
JA_IMPRESSA_ML = {'printed'} | {'ready_for_pickup', 'ready_for_dispatch', 'waiting_for_pickup'}
JA_SAIU = ('shipped', 'in_transit', 'out_for_delivery', 'delivered', 'not_delivered', 'returned')
_RE_ENVIO = re.compile(r'^\d{8,15}$')


class NaoConferido(RuntimeError):
    """Não deu para ter certeza da situação da venda. `inexistente` = o envio não é desta conta."""
    def __init__(self, msg, inexistente=False):
        super().__init__(msg)
        self.inexistente = inexistente


class PedidoInvalido(ValueError):
    """O que a tela mandou não serve; mensagem pronta para mostrar."""


def _lista(v):
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _ids_pedidos(tk, envio, sh):
    """Todos os pedidos que vão neste envio (`/shipments/{id}/items`; o `order_id` do envio está sendo retirado pelo ML)."""
    itens, erro = etiquetas._get(tk, '/shipments/%s/items' % envio)
    ids = {str(i['order_id']) for i in _lista(itens) if i.get('order_id')}
    if ids:
        return sorted(ids)
    if not sh.get('order_id'):
        raise NaoConferido('O Mercado Livre não informou o pedido deste envio (%s).' % (erro or 'veio vazio'))
    ids = {str(sh['order_id'])}
    ped, erro = etiquetas._get(tk, '/orders/%s' % sh['order_id'])
    if not isinstance(ped, dict):
        raise NaoConferido('Não consegui ler o pedido no Mercado Livre (%s).' % erro)
    if ped.get('pack_id'):                                   # carrinho: sem a lista de itens do envio, olha todos os pedidos do carrinho
        pack, erro = etiquetas._get(tk, '/packs/%s' % ped['pack_id'])
        if not isinstance(pack, dict):
            raise NaoConferido('Não consegui ler o carrinho no Mercado Livre (%s).' % erro)
        ids |= {str(o['id']) for o in _lista(pack.get('orders')) if o.get('id')}
    return sorted(ids)


def ler_envio(conta, tk, vendedor, envio):
    """Situação de AGORA no ML. Levanta NaoConferido se qualquer parte não puder ser lida."""
    sh, erro = etiquetas._get(tk, '/shipments/%s' % envio)
    if not isinstance(sh, dict) or not sh.get('status'):
        raise NaoConferido('Não consegui ler o envio %s no Mercado Livre (%s).' % (envio, erro or 'resposta vazia'), inexistente=erro in ('HTTP 403', 'HTTP 404'))
    status, sub = str(sh.get('status') or '').lower(), str(sh.get('substatus') or '').lower()
    info = {'envio': str(envio), 'conta': conta, 'venda': '', 'pedidos': [], 'itens': [], 'status': status, 'substatus': sub, 'rotulo': fontes.rotulo_envio(status, sub),
            'logistica': str(sh.get('logistic_type') or (sh.get('logistic') or {}).get('type') or ''), 'cancelada': status in ('cancelled', 'canceled'), 'parcial': False, 'bloqueio': ''}
    cancelados, outros = 0, []
    for oid in _ids_pedidos(tk, envio, sh):
        ped, erro = etiquetas._get(tk, '/orders/%s' % oid)
        if not isinstance(ped, dict) or not ped.get('status'):
            raise NaoConferido('Não consegui ler o pedido %s no Mercado Livre (%s).' % (oid, erro or 'resposta vazia'))
        dono = str((ped.get('seller') or {}).get('id') or '')
        if dono and dono != str(vendedor):
            raise NaoConferido('Este envio não é da conta %s.' % conta, inexistente=True)
        dele = str((ped.get('shipping') or {}).get('id') or '')
        if dele and dele != str(envio):
            continue                                         # outro pacote do mesmo carrinho
        info['venda'] = info['venda'] or str(ped.get('pack_id') or oid)
        sit = str(ped['status']).lower()
        if sit in ('cancelled', 'invalid', 'pending_cancel'):
            cancelados += 1
            continue
        if sit != 'paid':
            outros.append('%s está como "%s"' % (oid, sit))
        info['pedidos'].append(oid)
        for r in _lista(ped.get('order_items')):
            it = r.get('item') or {}
            info['itens'].append({'pedido': oid, 'sku': str(it.get('seller_sku') or it.get('seller_custom_field') or '').strip()[:80], 'titulo': str(it.get('title') or '')[:150], 'qtd': int(fontes._numero(r.get('quantity')) or 0)})
    if not info['pedidos'] and not cancelados and not info['cancelada']:
        raise NaoConferido('Não encontrei o pedido deste envio no Mercado Livre.')
    info['cancelada'] = info['cancelada'] or not info['pedidos']
    info['parcial'] = bool(cancelados and info['pedidos'])
    if outros:
        info['bloqueio'] = 'O pedido ' + '; '.join(outros) + ' no Mercado Livre. Confira a venda lá antes de enviar.'
    elif info['logistica'] == 'fulfillment':
        info['bloqueio'] = 'É do Full: quem envia é o Mercado Livre.'
    return info


def achar_envio(envio, conta_provavel=''):
    """Lê o envio na conta dona (ML19 ou ML44)."""
    contas = sorted(fontes.CONTAS, key=lambda c: c != conta_provavel)
    falha = None
    for conta in contas:
        try:
            tk = fontes.token(conta)
            return ler_envio(conta, tk, fontes._vendedor(conta, tk), envio)
        except NaoConferido as exc:
            if not exc.inexistente:
                raise
        except (fontes.FonteIndisponivel, RuntimeError) as exc:
            falha = exc
    if falha:
        raise NaoConferido('Não consegui conferir no Mercado Livre agora: %s' % str(falha)[:160])
    raise NaoConferido('Não achei o envio %s nas lojas ML19 e ML44. Confira se a etiqueta é do Mercado Livre.' % envio, inexistente=True)


def validar_envios(lista, maximo):
    """[{conta, envio}] da tela, sem repetição."""
    vistos, saida = set(), []
    if not isinstance(lista, list) or not 1 <= len(lista) <= maximo:
        raise PedidoInvalido('Marque de 1 a %d vendas por vez.' % maximo)
    for x in lista:
        conta, envio = (x or {}).get('conta') if isinstance(x, dict) else None, str((x or {}).get('envio') if isinstance(x, dict) else '')
        if conta not in fontes.CONTAS or not _RE_ENVIO.match(envio):
            raise PedidoInvalido('Conta ou número de envio inválido.')
        if envio not in vistos:
            vistos.add(envio)
            saida.append({'conta': conta, 'envio': envio})
    return saida


def _ler_varios(pares):
    """[(par, info|None, erro)] na mesma ordem, 8 de cada vez."""
    acesso = {}
    for conta in sorted({p['conta'] for p in pares}):
        tk = fontes.token(conta)
        acesso[conta] = (tk, fontes._vendedor(conta, tk))

    def um(p):
        try:
            return p, ler_envio(p['conta'], *acesso[p['conta']], p['envio']), ''
        except NaoConferido as exc:
            return p, None, str(exc)
    with ThreadPoolExecutor(8) as ex:
        return list(ex.map(um, pares)), acesso


def _res(info, status, mensagem, **mais):
    return dict({'envio': info['envio'], 'conta': info['conta'], 'status': status, 'mensagem': mensagem}, **mais)


def _anota_cancelada(info, quem=''):
    return registro.cancelar(info, 'Cancelada no Mercado Livre', quem)


# ---------------------------------------------------------------- nota fiscal (emissor do Mercado Livre)
def nota_do_pedido(tk, vendedor, pedido):
    """('nenhuma' | 'autorizada' | 'outra', número, situação). Levanta NaoConferido se não der para saber."""
    d, erro = etiquetas._get(tk, '/users/%s/invoices/orders/%s' % (vendedor, pedido))
    if erro == 'HTTP 404':
        return 'nenhuma', '', ''
    if isinstance(d, dict) and not d.get('status') and isinstance(d.get('results'), list):
        d = d['results']
    notas = [d] if isinstance(d, dict) and d.get('status') else d if isinstance(d, list) else None
    if notas is None or any(not isinstance(n, dict) or not n.get('status') for n in notas):
        raise NaoConferido('Não consegui conferir se já existe nota no Mercado Livre (%s). Nenhuma nota foi pedida.' % (erro or 'resposta diferente do esperado'))
    if not notas:
        return 'nenhuma', '', ''
    for n in notas:
        if str(n['status']).lower() == 'authorized':
            return 'autorizada', str(n.get('invoice_number') or ''), 'authorized'
    return 'outra', '', str(notas[-1]['status'])


def _erro_ml(r):
    try:
        d = r.json()
    except ValueError:
        d = {}
    d = d if isinstance(d, dict) else {}
    txt = str(d.get('message') or d.get('display_message') or d.get('error') or 'HTTP %s' % r.status_code)[:200]
    return txt + (' (código %s)' % str(d['error_code'])[:20] if d.get('error_code') else '')


def emitir_nota(conta, tk, vendedor, envio, quem):
    """Pede UMA nota ao emissor do ML para os pedidos deste envio. Nunca repete sozinho; resposta duvidosa fica como PEDIDA."""
    base = {'envio': envio, 'conta': conta}
    try:
        info = ler_envio(conta, tk, vendedor, envio)
        if info['cancelada']:
            _anota_cancelada(info, quem)
            return _res(base, 'CANCELADA', 'Venda cancelada: não emita nem envie.')
        if info['bloqueio']:
            return _res(base, 'PULADO', info['bloqueio'])
        if info['status'] != 'ready_to_ship' or info['substatus'] != 'invoice_pending':
            return _res(base, 'PULADO', 'O Mercado Livre não está esperando nota desta venda (situação: %s).' % info['rotulo'])
        achadas = [nota_do_pedido(tk, vendedor, p) for p in info['pedidos']]
    except NaoConferido as exc:
        return _res(base, 'ERRO', str(exc))
    for sit, numero, st in achadas:
        if sit == 'autorizada':
            registro.resultado_nota(info, 'EMITIDA', quem, numero)
            return _res(base, 'OK', 'Já tinha nota no Mercado Livre%s; não pedi outra.' % (' (nº %s)' % numero if numero else ''), numero=numero)
        if sit == 'outra':
            return _res(base, 'PULADO', 'Já existe uma nota desta venda no Mercado Livre com a situação "%s". Resolva por lá para não sair nota repetida.' % st[:40])
    pode, linha = registro.reservar_nota(info, quem)
    if not pode:
        return _res(base, 'PULADO', 'A nota desta venda já foi emitida.' if linha['nf_situacao'] == 'EMITIDA' else 'A nota desta venda já foi pedida às %s por %s. Espere %d minutos e confira de novo.' % (linha['nf_em'][11:16], linha['nf_por'] or 'alguém', registro.NF_ESPERA_MIN))
    duvida = 'Pedi a nota, mas ainda não veio a confirmação. NÃO emita por outro lugar: espere %d minutos e clique em emitir de novo, que eu confiro antes.' % registro.NF_ESPERA_MIN
    try:
        r = fontes._SESS.post('%s/users/%s/invoices/orders' % (fontes.API, vendedor), json={'orders': [int(p) for p in info['pedidos']]}, headers={'Authorization': 'Bearer ' + tk}, timeout=(5, 25))
    except requests.RequestException:
        return _res(base, 'AGUARDE', duvida)
    if 400 <= r.status_code < 500 and r.status_code not in (408, 409, 429):
        motivo = _erro_ml(r)
        registro.resultado_nota(info, 'ERRO', quem, erro=motivo)
        return _res(base, 'ERRO', 'O Mercado Livre recusou a nota: ' + motivo)
    try:                                                      # confere lendo de volta
        sit, numero, _ = nota_do_pedido(tk, vendedor, info['pedidos'][0])
    except NaoConferido:
        sit, numero = '', ''
    if sit != 'autorizada' and r.status_code in (200, 201):    # a consulta às vezes demora a mostrar a nota que a própria resposta já trouxe autorizada
        try:
            d = r.json()
        except ValueError:
            d = None
        if isinstance(d, dict) and str(d.get('status') or '').lower() == 'authorized':
            sit, numero = 'autorizada', str(d.get('invoice_number') or '')
    if sit == 'autorizada':
        registro.resultado_nota(info, 'EMITIDA', quem, numero)
        return _res(base, 'OK', 'Nota emitida e conferida no Mercado Livre%s.' % (' (nº %s)' % numero if numero else ''), numero=numero)
    return _res(base, 'AGUARDE', duvida)


# ---------------------------------------------------------------- etiqueta
def _baixar(tk, envios_, formato):
    """Bytes do PDF ou texto ZPL das etiquetas. Levanta NaoConferido com o motivo do ML."""
    try:
        r = fontes._SESS.get(fontes.API + '/shipment_labels', params={'shipment_ids': ','.join(envios_), 'response_type': 'pdf' if formato == 'pdf' else 'zpl2'}, headers={'Authorization': 'Bearer ' + tk}, timeout=(5, 25))
    except requests.RequestException as exc:
        raise NaoConferido('sem resposta do Mercado Livre (%s)' % type(exc).__name__)
    if r.status_code != 200:
        raise NaoConferido(_erro_ml(r))
    dados = r.content
    if formato == 'pdf':
        if not dados.startswith(b'%PDF'):
            raise NaoConferido('o arquivo do Mercado Livre não veio em PDF')
        return dados
    if dados.startswith(b'PK'):                              # o ML manda o ZPL dentro de um .zip
        try:
            with zipfile.ZipFile(io.BytesIO(dados)) as z:
                dados = b'\n'.join(z.read(i) for i in z.infolist() if i.filename.lower().endswith(('.txt', '.zpl')) and i.file_size < 20_000_000)
        except zipfile.BadZipFile:
            raise NaoConferido('o arquivo do Mercado Livre veio com defeito')
    if b'^XA' not in dados:
        raise NaoConferido('o arquivo do Mercado Livre não veio no formato da Zebra')
    return dados


def imprimir(pares, formato, quem, autorizado_por='', motivo=''):
    """{'arquivo': bytes|None, 'resultados': [...]}. Todos da MESMA conta. Reserva no banco ANTES de baixar."""
    com_autorizacao = bool(autorizado_por and motivo)
    lidos, acesso = _ler_varios(pares)
    resultados, bons = [], []
    for p, info, erro in lidos:
        if not info:
            resultados.append(_res(p, 'ERRO', erro))
        elif info['cancelada']:
            _anota_cancelada(info, quem)
            resultados.append(_res(p, 'CANCELADA', 'Venda cancelada: a etiqueta não foi impressa.'))
        elif info['bloqueio']:
            resultados.append(_res(p, 'PULADO', info['bloqueio']))
        elif info['status'] != 'ready_to_ship' or info['substatus'] not in {'ready_to_print'} | JA_IMPRESSA_ML:
            resultados.append(_res(p, 'PULADO', 'O Mercado Livre ainda espera a nota. Se ela acabou de ser emitida, aguarde alguns minutos e tente de novo.' if info['substatus'] == 'invoice_pending' else 'O Mercado Livre não deixa imprimir agora (situação: %s).' % info['rotulo']))
        else:
            bons.append(info)
    if bons:                                                  # a mesma etiqueta pode ter saído pela aba Etiquetas UpSeller: a planilha dela também conta
        antes = fontes.etiquetas_geradas_consultar([{'pedido': i['venda'], 'envio': i['envio'], 'upseller': ''} for i in bons])
        if not com_autorizacao:
            livres, nossas = [], registro.ler([i['envio'] for i in bons])
            for n, info in enumerate(bons):
                if n in antes:
                    resultados.append(_res(info, 'REPETIDA', 'Esta etiqueta já saiu pela aba Etiquetas UpSeller em %s.' % antes[n]['ultima']))
                elif info['substatus'] in JA_IMPRESSA_ML and not nossas.get(info['envio'], {}).get('etapa'):
                    resultados.append(_res(info, 'REPETIDA', 'O Mercado Livre já mostra esta etiqueta como impressa (saiu por fora desta aba).'))
                else:
                    livres.append(info)
            bons = livres
    if not bons:
        return {'arquivo': None, 'resultados': resultados}
    reservas = registro.reservar_impressao(bons, quem, autorizado_por if com_autorizacao else '', motivo if com_autorizacao else '')
    vao = []
    for info in bons:
        r = reservas[info['envio']]
        if r['ok']:
            vao.append(info)
            continue
        l = r['linha']
        if l['etapa'] in ('CANCELADA', 'COLETADA'):
            resultados.append(_res(info, 'PULADO', 'Esta venda já foi coletada.' if l['etapa'] == 'COLETADA' else 'Esta venda foi anotada como cancelada.'))
        else:
            resultados.append(_res(info, 'REPETIDA', 'Já foi impressa em %s por %s%s.' % (_quando(l['impressa_em']), l['impressa_por'] or 'alguém', ' e já está embalada' if l['etapa'] == 'EMBALADA' else '')))
    if not vao:
        return {'arquivo': None, 'resultados': resultados}
    try:
        arquivo = _baixar(acesso[vao[0]['conta']][0], [i['envio'] for i in vao], formato)
    except NaoConferido as exc:
        registro.desfazer_impressao(vao, {i['envio'] for i in vao if reservas[i['envio']]['nova']}, quem, str(exc))
        resultados += [_res(i, 'ERRO', 'A etiqueta não saiu: %s. Pode tentar de novo.' % exc) for i in vao]
        return {'arquivo': None, 'resultados': resultados}
    resultados += [_res(i, 'OK', 'Etiqueta no arquivo.' + (' ATENÇÃO: parte deste carrinho foi cancelada; envie só o que aparece na tela.' if i['parcial'] else '')) for i in vao]
    return {'arquivo': arquivo, 'resultados': resultados, 'impressas': [dict(i, repetida=not reservas[i['envio']]['nova'] or com_autorizacao) for i in vao]}


def anotar_na_planilha(impressas, nome, autorizado_por, motivo):
    """Avisa a aba Etiquetas UpSeller que estas já saíram (para ela também barrar). O banco já guardou: falha aqui só avisa."""
    try:
        fontes.etiquetas_geradas_registrar([{'pedido': i['venda'], 'envio': i['envio'], 'upseller': '', 'tipo': 'REIMPRESSAO' if i['repetida'] and autorizado_por else 'GERADA', 'conta': i['conta'], 'plataforma': 'ML',
                                             'skus': texto_itens(i['itens']), 'arquivo': nome, 'autorizado_por': autorizado_por, 'motivo': motivo} for i in impressas])
        return True
    except fontes.FonteIndisponivel:
        return False


def texto_itens(itens):
    return ', '.join('%s x%s' % (i.get('sku') or '(sem SKU)', i.get('qtd')) for i in itens)[:300]


def _quando(t):
    return '%s/%s às %s' % (t[8:10], t[5:7], t[11:16]) if len(t) >= 16 else 'outro momento'


# ---------------------------------------------------------------- conferência das que já têm etiqueta
def conferir(pares):
    """Relê no ML as impressas/embaladas: anota as canceladas e as que o ML já mostra como enviadas."""
    saida = []
    for p, info, erro in _ler_varios(pares)[0]:
        if not info:
            saida.append(_res(p, 'ERRO', erro))
        elif info['cancelada']:
            l = _anota_cancelada(info)
            saida.append(_res(p, 'CANCELADA', 'Cancelada no Mercado Livre' + ('; o pacote já estava embalado.' if l['etapa_antes'] == 'EMBALADA' else '.')))
        elif info['status'] in JA_SAIU:
            registro.coletar(info, 'Mercado Livre', pelo_ml=True)
            saida.append(_res(p, 'SAIU', 'O Mercado Livre já mostra como enviada.'))
        else:
            saida.append(_res(p, 'OK', info['bloqueio'] or info['rotulo']))
    return saida


# ---------------------------------------------------------------- bipe
def ler_codigo(texto):
    """Número do envio a partir do que o leitor mandou: código de barras (só números) ou QR do ML ({"id":"…"}, que no teclado
    brasileiro chega com os sinais trocados). '' se não for uma etiqueta de envio."""
    t = str(texto or '').strip()[:600]
    if _RE_ENVIO.match(t):
        return t
    try:
        d = json.loads(t)
        if isinstance(d, dict) and _RE_ENVIO.match(str(d.get('id') or '')):
            return str(d['id'])
    except ValueError:
        pass
    m = re.search(r'(?<![A-Za-z_])id[^0-9A-Za-z]{1,6}(\d{8,15})(?!\d)', t, re.I)
    return m.group(1) if m else ''


def _tela_bipe(cor, titulo, texto, info=None, linha=None, **mais):
    itens = (info or {}).get('itens') or (linha or {}).get('itens') or []
    return dict({'cor': cor, 'titulo': titulo, 'texto': texto, 'envio': (info or linha or {}).get('envio', ''), 'conta': (info or linha or {}).get('conta', ''), 'venda': (info or linha or {}).get('venda', ''),
                 'itens': [{'sku': i.get('sku'), 'titulo': i.get('titulo'), 'qtd': i.get('qtd')} for i in itens]}, **mais)


def bipar(codigo, modo, quem):
    """modo: embalar | coleta | consultar. Verde = pode seguir; amarelo = já foi feito; vermelho = pare."""
    envio = ler_codigo(codigo)
    if not envio:
        chave = re.fullmatch(r'\d{44}', re.sub(r'\D', '', str(codigo or '')))
        return _tela_bipe('vermelho', 'Código não reconhecido', 'Este é o código da nota fiscal. Bipe o código de barras do envio, na etiqueta do Mercado Livre.' if chave else 'Bipe o código de barras ou o QR da etiqueta de envio do Mercado Livre.')
    linha = registro.ler([envio]).get(envio)
    try:
        info = achar_envio(envio, (linha or {}).get('conta', ''))
    except NaoConferido as exc:
        if exc.inexistente and not linha:
            return _tela_bipe('vermelho', 'Etiqueta não encontrada', str(exc), {'envio': envio})
        return _tela_bipe('vermelho', 'Não consegui conferir', '%s Nada foi registrado: não envie ainda e bipe de novo.' % exc, {'envio': envio}, linha)
    if info['cancelada']:
        l = _anota_cancelada(info, quem) if modo != 'consultar' or linha else {}
        antes = l.get('etapa_antes') or ''
        return _tela_bipe('vermelho', 'CANCELADA: NÃO ENVIAR', 'A venda foi cancelada no Mercado Livre. ' + ('O pacote já estava embalado: tire da pilha da coleta e devolva o produto ao estoque.' if antes == 'EMBALADA' else 'Não embale. Separe o produto e devolva ao estoque.'), info, linha)
    if info['bloqueio']:
        return _tela_bipe('vermelho', 'NÃO ENVIAR ainda', info['bloqueio'], info, linha)
    aviso = ' ATENÇÃO: parte deste carrinho foi cancelada. Envie só os produtos desta tela.' if info['parcial'] else ''
    etapa = (linha or {}).get('etapa', '')
    if info['status'] in JA_SAIU:
        if modo != 'consultar' and linha:
            registro.coletar(info, 'Mercado Livre', pelo_ml=True)
        return _tela_bipe('amarelo', 'JÁ FOI ENVIADA', 'O Mercado Livre mostra este envio como "%s". Se há outro pacote na sua mão, é repetido: não envie.' % info['rotulo'], info, linha)
    if modo == 'consultar':
        if etapa == 'COLETADA':
            return _tela_bipe('amarelo', 'Já entregue na coleta', 'Em %s por %s.' % (_quando(linha['coletada_em']), linha['coletada_por']), info, linha)
        if etapa == 'EMBALADA':
            return _tela_bipe('verde', 'Embalada, pronta para coleta', 'Embalada em %s por %s.%s' % (_quando(linha['embalada_em']), linha['embalada_por'], aviso), info, linha, desfazer=True)
        return _tela_bipe('azul', 'Ainda não foi embalada', ('Etiqueta impressa em %s por %s.' % (_quando(linha['impressa_em']), linha['impressa_por']) if etapa == 'IMPRESSA' else 'Situação no Mercado Livre: %s.' % info['rotulo']) + aviso, info, linha)
    if info['status'] != 'ready_to_ship' or info['substatus'] in ('invoice_pending', 'buffered'):
        return _tela_bipe('vermelho', 'NÃO ENVIAR ainda', 'Situação no Mercado Livre: %s.' % info['rotulo'], info, linha)
    if modo == 'embalar':
        feito, l = registro.embalar(info, quem, '' if etapa else 'etiqueta impressa por fora desta aba')
        if feito:
            return _tela_bipe('verde', 'Embalada agora: pronta para coleta', 'Confira os produtos e a quantidade.' + aviso, info, l, desfazer=True)
        if l['etapa'] == 'EMBALADA':
            return _tela_bipe('amarelo', 'JÁ FOI EMBALADA', 'Em %s por %s. Não embale de novo.' % (_quando(l['embalada_em']), l['embalada_por']), info, l, desfazer=True)
        return _tela_bipe('amarelo' if l['etapa'] == 'COLETADA' else 'vermelho', 'JÁ SAIU NA COLETA' if l['etapa'] == 'COLETADA' else 'NÃO ENVIAR', ('Entregue em %s por %s. Não embale de novo.' % (_quando(l['coletada_em']), l['coletada_por'])) if l['etapa'] == 'COLETADA' else 'A venda está anotada como cancelada.', info, l)
    feito, l = registro.coletar(info, quem)
    if feito:
        return _tela_bipe('verde', 'Entregue na coleta', 'Pode entregar ao motorista.' + aviso, info, l)
    if l and l['etapa'] == 'COLETADA':
        return _tela_bipe('amarelo', 'JÁ TINHA SIDO ENTREGUE', 'Em %s por %s. Confira se não é um pacote repetido.' % (_quando(l['coletada_em']), l['coletada_por']), info, l)
    if l and l['etapa'] == 'CANCELADA':
        return _tela_bipe('vermelho', 'NÃO ENVIAR', 'A venda está anotada como cancelada.', info, l)
    return _tela_bipe('vermelho', 'AINDA NÃO FOI EMBALADA', 'Este pacote não foi bipado na embalagem. Bipe primeiro em "Embalar" e confira o produto.', info, l)
