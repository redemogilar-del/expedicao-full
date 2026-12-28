"""Registro das etapas da expedição (uma linha por ENVIO = uma etiqueta) e o histórico de tudo que foi feito.

Etapas: '' (nada impresso) -> IMPRESSA -> EMBALADA (pronta para coleta) -> COLETADA. CANCELADA encerra em qualquer ponto.
A nota fiscal anda separada (`nf_situacao`: '' / PEDIDA / EMITIDA / ERRO), porque pode ser emitida por fora.

Regra de ouro: quem decide se pode é o próprio comando no banco (`UPDATE ... WHERE etapa = ... RETURNING`). Dois computadores
ao mesmo tempo no mesmo envio: um consegue, o outro recebe "já foi". Nada aqui consulta o Mercado Livre.
"""
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import banco

FUSO = ZoneInfo('America/Sao_Paulo')
NF_ESPERA_MIN = 10          # nota pedida e sem resposta: só depois disso (e com o ML dizendo que não há nota) pode pedir de novo

banco.registrar_tabelas([
    """CREATE TABLE IF NOT EXISTS exp_envios (
        envio TEXT PRIMARY KEY, conta TEXT NOT NULL, venda TEXT NOT NULL DEFAULT '', pedidos TEXT NOT NULL DEFAULT '', itens TEXT NOT NULL DEFAULT '[]',
        etapa TEXT NOT NULL DEFAULT '', vezes INTEGER NOT NULL DEFAULT 0,
        impressa_em TEXT NOT NULL DEFAULT '', impressa_por TEXT NOT NULL DEFAULT '', embalada_em TEXT NOT NULL DEFAULT '', embalada_por TEXT NOT NULL DEFAULT '',
        coletada_em TEXT NOT NULL DEFAULT '', coletada_por TEXT NOT NULL DEFAULT '', cancelada_em TEXT NOT NULL DEFAULT '', separada_em TEXT NOT NULL DEFAULT '', separada_por TEXT NOT NULL DEFAULT '', etapa_antes TEXT NOT NULL DEFAULT '',
        nf_situacao TEXT NOT NULL DEFAULT '', nf_numero TEXT NOT NULL DEFAULT '', nf_em TEXT NOT NULL DEFAULT '', nf_por TEXT NOT NULL DEFAULT '', nf_erro TEXT NOT NULL DEFAULT '',
        criado_em TEXT NOT NULL, atualizado_em TEXT NOT NULL)""",
    'CREATE INDEX IF NOT EXISTS exp_envios_etapa ON exp_envios (etapa)',
    'CREATE INDEX IF NOT EXISTS exp_envios_venda ON exp_envios (venda)',
    """CREATE TABLE IF NOT EXISTS exp_historico (
        id {id}, em TEXT NOT NULL, envio TEXT NOT NULL, conta TEXT NOT NULL, venda TEXT NOT NULL, acao TEXT NOT NULL,
        quem TEXT NOT NULL DEFAULT '', autorizado_por TEXT NOT NULL DEFAULT '', motivo TEXT NOT NULL DEFAULT '', detalhe TEXT NOT NULL DEFAULT '')""",
    'CREATE INDEX IF NOT EXISTS exp_historico_envio ON exp_historico (envio)',
])


def agora(menos_min=0):
    return (datetime.now(FUSO) - timedelta(minutes=menos_min)).strftime('%Y-%m-%d %H:%M:%S')


def _anota(t, info, acao, quem='', autorizado_por='', motivo='', detalhe=''):
    t.sql('INSERT INTO exp_historico (em, envio, conta, venda, acao, quem, autorizado_por, motivo, detalhe) VALUES (?,?,?,?,?,?,?,?,?)',
          [agora(), info['envio'], info['conta'], info.get('venda', ''), acao, quem[:80], autorizado_por[:80], motivo[:300], str(detalhe)[:300]])


def _garante(t, info):
    h = agora()
    t.sql("""INSERT INTO exp_envios (envio, conta, venda, pedidos, itens, criado_em, atualizado_em) VALUES (?,?,?,?,?,?,?)
             ON CONFLICT (envio) DO UPDATE SET conta = excluded.conta, venda = excluded.venda, pedidos = excluded.pedidos, itens = excluded.itens""",
          [info['envio'], info['conta'], info.get('venda', ''), ','.join(info.get('pedidos') or []), json.dumps(info.get('itens') or [], ensure_ascii=False), h, h])


def _linha(t, envio):
    r = t.sql('SELECT * FROM exp_envios WHERE envio = ?', [envio])
    return r[0] if r else None


def _saida(l):
    l = dict(l)
    try:
        l['itens'] = json.loads(l['itens'])
    except ValueError:
        l['itens'] = []
    return l


def ler(envios):
    """{envio: linha} dos que têm registro."""
    envios = [str(e) for e in envios]
    if not envios:
        return {}
    with banco.transacao() as t:
        return {l['envio']: _saida(l) for l in t.sql('SELECT * FROM exp_envios WHERE envio IN (%s)' % ','.join('?' * len(envios)), envios)}


def abertas(limite=1500):
    """Impressas ou embaladas que ainda não saíram, e as canceladas com etiqueta até alguém confirmar que separou o pacote."""
    with banco.transacao() as t:
        return [_saida(l) for l in t.sql("""SELECT * FROM exp_envios WHERE etapa IN ('IMPRESSA', 'EMBALADA')
            OR (etapa = 'CANCELADA' AND etapa_antes IN ('IMPRESSA', 'EMBALADA') AND separada_em = '') ORDER BY atualizado_em DESC LIMIT ?""", [limite])]


def historico(de, ate, limite=20000):
    """Histórico do período (dias inteiros, 'aaaa-mm-dd'), do mais antigo ao mais novo."""
    with banco.transacao() as t:
        return t.sql('SELECT em, envio, conta, venda, acao, quem, autorizado_por, motivo, detalhe FROM exp_historico WHERE em >= ? AND em <= ? ORDER BY id LIMIT ?', [de + ' 00:00:00', ate + ' 23:59:59', limite])


# ---------------------------------------------------------------- etiqueta
def reservar_impressao(infos, quem, autorizado_por='', motivo=''):
    """Marca como IMPRESSA antes de baixar a etiqueta. {envio: {'ok', 'nova', 'linha'}}: só quem vier ok pode ser impresso.
    Com `autorizado_por` + `motivo`, a que já saiu antes pode sair de novo (menos cancelada e coletada)."""
    saida = {}
    with banco.transacao() as t:
        for info in sorted(infos, key=lambda i: i['envio']):            # sempre na mesma ordem: dois lotes juntos não travam um ao outro
            _garante(t, info)
            h, e = agora(), info['envio']
            nova = t.sql("UPDATE exp_envios SET etapa = 'IMPRESSA', vezes = 1, impressa_em = ?, impressa_por = ?, atualizado_em = ? WHERE envio = ? AND etapa = '' RETURNING envio", [h, quem, h, e])
            outra = [] if nova or not (autorizado_por and motivo) else t.sql("UPDATE exp_envios SET vezes = vezes + 1, atualizado_em = ? WHERE envio = ? AND etapa IN ('IMPRESSA', 'EMBALADA') RETURNING envio", [h, e])
            if nova or outra:
                _anota(t, info, 'IMPRESSA' if nova and not autorizado_por else 'REIMPRESSA', quem, autorizado_por, motivo)
            saida[e] = {'ok': bool(nova or outra), 'nova': bool(nova), 'linha': _saida(_linha(t, e))}
    return saida


def desfazer_impressao(infos, novas, quem, motivo):
    """O ML não entregou o arquivo: a etiqueta volta a poder ser impressa. `novas` = envios que esta mesma chamada marcou pela 1ª vez."""
    with banco.transacao() as t:
        for info in infos:
            e, h = info['envio'], agora()
            if e in novas:
                t.sql("UPDATE exp_envios SET etapa = '', vezes = 0, impressa_em = '', impressa_por = '', atualizado_em = ? WHERE envio = ? AND etapa = 'IMPRESSA' AND vezes = 1", [h, e])
            else:
                t.sql('UPDATE exp_envios SET vezes = vezes - 1, atualizado_em = ? WHERE envio = ? AND vezes > 1', [h, e])
            _anota(t, info, 'IMPRESSAO_NAO_SAIU', quem, motivo=motivo)


# ---------------------------------------------------------------- bipes
def embalar(info, quem, detalhe=''):
    """(feito, linha). Só a primeira vez faz; a segunda recebe a linha com quem e quando."""
    with banco.transacao() as t:
        _garante(t, info)
        h = agora()
        ok = t.sql("UPDATE exp_envios SET etapa = 'EMBALADA', embalada_em = ?, embalada_por = ?, atualizado_em = ? WHERE envio = ? AND etapa IN ('', 'IMPRESSA') RETURNING envio", [h, quem, h, info['envio']])
        if ok:
            _anota(t, info, 'EMBALADA', quem, detalhe=detalhe)
        return bool(ok), _saida(_linha(t, info['envio']))


def coletar(info, quem, pelo_ml=False):
    """(feito, linha). No bipe da coleta só sai o que foi embalado; `pelo_ml` = o ML já mostra como enviado."""
    with banco.transacao() as t:
        de = "('IMPRESSA', 'EMBALADA')" if pelo_ml else "('EMBALADA')"
        h = agora()
        ok = t.sql("UPDATE exp_envios SET etapa = 'COLETADA', coletada_em = ?, coletada_por = ?, atualizado_em = ? WHERE envio = ? AND etapa IN " + de + ' RETURNING envio', [h, quem, h, info['envio']])
        if ok:
            _anota(t, info, 'COLETADA', quem)
        l = _linha(t, info['envio'])
        return bool(ok), _saida(l) if l else None


def cancelar(info, motivo, quem=''):
    """Anota a venda cancelada (uma vez). Devolve a linha; `etapa_antes` diz se o pacote já estava impresso/embalado."""
    with banco.transacao() as t:
        _garante(t, info)
        h = agora()
        if t.sql("UPDATE exp_envios SET etapa_antes = etapa, etapa = 'CANCELADA', cancelada_em = ?, atualizado_em = ? WHERE envio = ? AND etapa <> 'CANCELADA' RETURNING envio", [h, h, info['envio']]):
            _anota(t, info, 'CANCELADA', quem, motivo=motivo)
        return _saida(_linha(t, info['envio']))


def separar_canceladas(envios, quem):
    """Alguém confirmou que tirou estes pacotes cancelados da bancada. Devolve quantos."""
    n = 0
    with banco.transacao() as t:
        for e in sorted(envios):
            if t.sql("UPDATE exp_envios SET separada_em = ?, separada_por = ?, atualizado_em = ? WHERE envio = ? AND etapa = 'CANCELADA' AND separada_em = '' RETURNING envio", [agora(), quem, agora(), e]):
                _anota(t, _linha(t, e), 'CANCELADA_SEPARADA', quem)
                n += 1
    return n


def desfazer_embalagem(envio, quem, motivo):
    """Bipou errado: volta para IMPRESSA (ou para nada, se a etiqueta saiu por fora do site)."""
    with banco.transacao() as t:
        l = _linha(t, envio)
        if not l:
            return False
        ok = t.sql("UPDATE exp_envios SET etapa = CASE WHEN vezes > 0 THEN 'IMPRESSA' ELSE '' END, embalada_em = '', embalada_por = '', atualizado_em = ? WHERE envio = ? AND etapa = 'EMBALADA' RETURNING envio", [agora(), envio])
        if ok:
            _anota(t, l, 'BIPE_DESFEITO', quem, motivo=motivo)
        return bool(ok)


# ---------------------------------------------------------------- nota fiscal
def reservar_nota(info, quem):
    """(pode, linha). Marca PEDIDA antes de chamar o ML. Chame só depois de conferir no ML que não existe nota."""
    with banco.transacao() as t:
        _garante(t, info)
        ok = t.sql("""UPDATE exp_envios SET nf_situacao = 'PEDIDA', nf_em = ?, nf_por = ?, nf_erro = '', atualizado_em = ? WHERE envio = ? AND etapa <> 'CANCELADA'
                      AND (nf_situacao IN ('', 'ERRO') OR (nf_situacao = 'PEDIDA' AND nf_em < ?)) RETURNING envio""", [agora(), quem, agora(), info['envio'], agora(NF_ESPERA_MIN)])
        if ok:
            _anota(t, info, 'NF_PEDIDA', quem)
        return bool(ok), _saida(_linha(t, info['envio']))


def resultado_nota(info, situacao, quem='', numero='', erro=''):
    """situacao: EMITIDA (com número) ou ERRO (recusa clara: pode tentar de novo). Sem resposta clara, não chame: fica PEDIDA."""
    with banco.transacao() as t:
        _garante(t, info)
        if t.sql("UPDATE exp_envios SET nf_situacao = ?, nf_numero = ?, nf_erro = ?, atualizado_em = ? WHERE envio = ? AND nf_situacao <> 'EMITIDA' RETURNING envio", [situacao, str(numero)[:30], erro[:300], agora(), info['envio']]):
            _anota(t, info, 'NF_' + situacao, quem, motivo=erro, detalhe=numero)
