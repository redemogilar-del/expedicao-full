"""Vendas que o Mercado Livre dividiu em mais de um pacote (uma etiqueta por envio). Sem Flask.

O ML às vezes separa uma venda (carrinho / pack) em dois ou mais envios. O comprador recebe o primeiro pacote, acha
que veio pela metade e abre reclamação antes do outro chegar. Aqui:

  estado(...)  — SOMENTE LEITURA: lê a conversa pós-venda e diz se o aviso já foi enviado e se o ML deixa enviar.
  avisar(...)  — SEXTA escrita no ML: manda UMA mensagem ao comprador avisando que a compra veio em N pacotes.

Regras (iguais às das outras escritas): só envia com confirmação, relê o carrinho na hora (precisa continuar dividido),
nunca manda o aviso duas vezes (a própria conversa do ML é o registro: se já tem uma mensagem nossa com o aviso,
não manda de novo, mesmo depois de reiniciar o site), nunca repete o envio sozinho e confere depois de enviar.

Mercado Envios 2: a primeira mensagem do vendedor tem de ir pelo "motivo para comunicar" (action guide), opção
OTHER (texto livre, até 350 caracteres, só caracteres latinos). O ML deixa UMA mensagem por motivo até o comprador
responder (cap_available). Se a conversa já está aberta (o comprador escreveu), vai pela conversa normal.
"""
import re
import threading
import time

import requests

import envios
import fontes

CONFIRMACAO = 'AVISAR_PACOTES'
MAX_POR_CHAMADA = 10
MAX_TEXTO = 350                  # limite do ML para o vendedor
JANELA = 600                     # anti clique duplo: o mesmo carrinho não é enviado de novo por 10 minutos (mesmo se a conferência falhar)
MARCA = 'dividiu a sua compra em'
_ID = re.compile(r'^\d{3,20}$')
_RECENTES, _LOCK = {}, threading.Lock()


MODELO = ('Olá! O Mercado Livre dividiu a sua compra em {n} pacotes, que podem chegar em dias diferentes. '
          'Por favor, aguarde a chegada de todos. Cada caixa tem uma etiqueta "Pacote X de {n}". '
          'Se houver algum problema, envie fotos de todos os pacotes mostrando o que está errado. Obrigado!')


def texto_aviso(pacotes):
    """Mensagem ao comprador (até 350 caracteres, só latin-1: o ML recusa outros caracteres)."""
    t = MODELO.format(n=int(pacotes))
    t.encode('latin-1')
    if len(t) > MAX_TEXTO:
        raise ValueError('aviso passou de %d caracteres' % MAX_TEXTO)
    return t


def _reservar(chave):
    agora = time.monotonic()
    with _LOCK:
        for k in [k for k, t in _RECENTES.items() if agora - t > JANELA]:
            _RECENTES.pop(k, None)
        if chave in _RECENTES:
            return False
        _RECENTES[chave] = agora
        return True


def _liberar(chave):
    with _LOCK:
        _RECENTES.pop(chave, None)


def validar(c):
    """(lista de {'conta', 'pack'}) ou erro claro."""
    lista = c.get('vendas')
    if not isinstance(lista, list) or not 1 <= len(lista) <= MAX_POR_CHAMADA:
        raise envios.ArquivoInvalido('Escolha de 1 a %d vendas por vez.' % MAX_POR_CHAMADA)
    saida, vistos = [], set()
    for v in lista:
        if not isinstance(v, dict) or v.get('conta') not in fontes.CONTAS or not _ID.match(str(v.get('pack') or '')):
            raise envios.ArquivoInvalido('Venda inválida (só Mercado Livre, ML19 ou ML44).')
        k = (v['conta'], str(v['pack']))
        if k not in vistos:
            vistos.add(k)
            saida.append({'conta': k[0], 'pack': k[1]})
    return saida


def _mensagens(tk, vendedor, pack):
    """Mensagens da conversa pós-venda (sem marcar como lidas). [] se ainda não há conversa."""
    try:
        d = fontes._ml(tk, '/messages/packs/%s/sellers/%s' % (pack, vendedor), {'tag': 'post_sale', 'mark_as_read': 'false', 'limit': 50})
    except RuntimeError as exc:
        if re.search(r'\b404\b', str(exc)):
            return []
        raise
    return [m for m in ((d or {}).get('messages') or []) if isinstance(m, dict)]


def _aviso_enviado(msgs, vendedor):
    """Data (dd/mm/aaaa) da nossa mensagem de aviso, ou '' se não há."""
    for m in msgs:
        if str((m.get('from') or {}).get('user_id') or '') == str(vendedor) and MARCA in str(m.get('text') or ''):
            d = str(((m.get('message_date') or {}).get('created')) or '')
            return '%s/%s/%s' % (d[8:10], d[5:7], d[:4]) if re.match(r'^\d{4}-\d{2}-\d{2}', d) else 'sim'
    return ''


def _comprador_escreveu(msgs, vendedor):
    return any(str((m.get('from') or {}).get('user_id') or '') not in ('', str(vendedor)) for m in msgs)


def _cota_other(tk, pack):
    """Quantas mensagens do motivo OTHER o ML ainda deixa mandar (None = não consegui ler)."""
    try:
        d = fontes._ml(tk, '/messages/action_guide/packs/%s/caps_available' % pack, {'tag': 'post_sale'})
    except RuntimeError:
        return None
    lista = d if isinstance(d, list) else ((d or {}).get('caps_available') or (d or {}).get('options') or [])
    for o in lista:
        if isinstance(o, dict) and str(o.get('option_id') or o.get('id') or '') == 'OTHER':
            try:
                return int(o.get('cap_available'))
            except (TypeError, ValueError):
                return None
    return None


def estado(conta, tk, vendedor, pack):
    """{'conta', 'pack', 'estado': enviado | pode | bloqueado | erro, 'data', 'mensagem'}. Somente leitura."""
    r = {'conta': conta, 'pack': pack, 'estado': 'erro', 'data': '', 'mensagem': ''}
    try:
        msgs = _mensagens(tk, vendedor, pack)
    except RuntimeError as exc:
        r['mensagem'] = 'Não consegui ler a conversa desta venda agora (%s).' % str(exc)[:80]
        return r
    data = _aviso_enviado(msgs, vendedor)
    if data:
        r.update(estado='enviado', data=data, mensagem='Aviso já enviado ao comprador' + (' em ' + data if data != 'sim' else '') + '.')
        return r
    if _comprador_escreveu(msgs, vendedor):
        r.update(estado='pode', mensagem='A conversa já está aberta: o aviso vai pela conversa.')
        return r
    cota = _cota_other(tk, pack)
    if cota == 0:
        r.update(estado='bloqueado', mensagem='O Mercado Livre não deixa mandar outra mensagem agora (já foi enviada uma e o comprador ainda não respondeu).')
    else:
        r.update(estado='pode', mensagem='Pode enviar o aviso.')
    return r


def _motivo(resp):
    try:
        d = resp.json()
        msg = (d.get('message') or d.get('error') or '') if isinstance(d, dict) else ''
        causa = d.get('cause') if isinstance(d, dict) else None
        if causa:
            msg = '%s (%s)' % (msg, str(causa)[:120])
    except ValueError:
        msg = ''
    return str(msg or resp.text or '')[:240]


def _comprador(tk, pack):
    """id do comprador (do 1º pedido do carrinho), para a conversa normal."""
    try:
        p = fontes._ml(tk, '/packs/%s' % pack) or {}
        uid = str((p.get('buyer') or {}).get('id') or '')
        if uid:
            return uid
        oid = ((p.get('orders') or [{}])[0] or {}).get('id')
        return str(((fontes._ml(tk, '/orders/%s' % oid) or {}).get('buyer') or {}).get('id') or '')
    except (RuntimeError, ValueError, AttributeError, IndexError):
        return ''


def _post(tk, caminho, corpo):
    return fontes._SESS.post(fontes.API + caminho, params={'tag': 'post_sale'}, json=corpo, headers={'Authorization': 'Bearer ' + tk}, timeout=(5, 25))


def avisar(conta, tk, vendedor, pack):
    """Manda o aviso UMA vez. status: OK / PULADO / ERRO / NAO_CONFIRMADO. Nunca repete o envio sozinho."""
    r = {'conta': conta, 'pack': pack, 'status': 'PULADO', 'mensagem': '', 'pacotes': 0}
    info = fontes.info_pack(tk, pack)                                   # relê o carrinho na hora (sem cache)
    if info is None or not info['completo']:
        r.update(status='ERRO', mensagem='Nada foi enviado: não consegui reler a venda no Mercado Livre. Tente de novo.')
        return r
    if len(info['envios']) < 2:
        r['mensagem'] = 'A venda não está mais dividida em pacotes no Mercado Livre. Nada foi enviado.'
        return r
    r['pacotes'] = len(info['envios'])
    try:
        msgs = _mensagens(tk, vendedor, pack)
    except RuntimeError as exc:
        r.update(status='ERRO', mensagem='Nada foi enviado: não consegui ler a conversa (%s). Tente de novo.' % str(exc)[:80])
        return r
    data = _aviso_enviado(msgs, vendedor)
    if data:
        r['mensagem'] = 'O aviso já tinha sido enviado' + (' em ' + data if data != 'sim' else '') + '. Não mandei de novo.'
        return r
    texto = texto_aviso(r['pacotes'])
    chave = (conta, pack)
    if not _reservar(chave):
        r['mensagem'] = 'O aviso desta venda acabou de ser enviado. Busque de novo daqui a alguns minutos para conferir.'
        return r
    resp, via = None, 'motivo'
    try:
        if _comprador_escreveu(msgs, vendedor):                         # conversa aberta: vai pela conversa normal
            via = 'conversa'
            uid = _comprador(tk, pack)
            if not uid:
                _liberar(chave)
                r.update(status='ERRO', mensagem='Nada foi enviado: não identifiquei o comprador. Tente de novo.')
                return r
            resp = _post(tk, '/messages/packs/%s/sellers/%s' % (pack, vendedor), {'from': {'user_id': str(vendedor)}, 'to': {'user_id': uid}, 'text': texto})
        else:
            resp = _post(tk, '/messages/action_guide/packs/%s/option' % pack, {'option_id': 'OTHER', 'text': texto})
    except requests.RequestException:
        pass                                                            # pode ter chegado: não repete; a conferência abaixo decide
    if resp is not None and not resp.ok:
        _liberar(chave)                                                 # recusado (ou 409: outra mensagem em andamento): nada foi enviado, pode tentar de novo depois
        r.update(status='ERRO', mensagem='O Mercado Livre recusou o aviso (HTTP %s, %s): %s' % (resp.status_code, via, _motivo(resp)))
        return r
    try:
        depois = _aviso_enviado(_mensagens(tk, vendedor, pack), vendedor)
    except RuntimeError:
        depois = ''
    if depois:
        r.update(status='OK', mensagem='Aviso enviado e conferido no Mercado Livre.')
    else:
        moderada = ''
        try:
            d = resp.json() if resp is not None else {}
            if isinstance(d, dict) and str(d.get('status') or '') == 'moderated':
                moderada = ' O Mercado Livre segurou a mensagem para revisão (moderação).'
        except ValueError:
            pass
        r.update(status='NAO_CONFIRMADO', mensagem='O aviso ainda não aparece na conversa.' + moderada + ' Busque de novo em alguns minutos antes de tentar outra vez, para não mandar duas vezes.')
    return r
