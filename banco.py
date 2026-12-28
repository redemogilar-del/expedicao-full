"""Banco de dados do site (PostgreSQL): conexão e tabelas. Sem Flask e sem regra de negócio.

`EXP_BANCO_URL` = endereço do PostgreSQL (no Render: "Internal Database URL"). `sqlite:///arquivo.db` serve só para testes
e para rodar no computador: no Render o disco é apagado a cada publicação, então lá o SQLite é recusado.

Uso:  with banco.transacao() as t:  linhas = t.sql('SELECT ... WHERE envio = ?', [envio])
Tudo dentro do `with` grava junto ou não grava nada. O marcador é sempre `?` (vira `%s` no PostgreSQL).
Módulo novo com tabela própria: `banco.registrar_tabelas([...])` ao importar (só `CREATE ... IF NOT EXISTS`).
"""
import os
import re
import sqlite3
import threading
from contextlib import contextmanager


class BancoIndisponivel(RuntimeError):
    """Mensagem pronta para a tela."""


FALTA = 'O banco de dados ainda não está ligado (falta a variável EXP_BANCO_URL no Render). Sem ele o site não emite, não imprime e não registra bipe, para nada sair repetido.'
_TRAVA = threading.Lock()
_TABELAS, _PRONTO = [], set()


def registrar_tabelas(comandos):
    _TABELAS.extend(comandos)
    _PRONTO.clear()


def endereco():
    return os.getenv('EXP_BANCO_URL', '').strip()


def configurado():
    return bool(endereco())


class _Transacao:
    def __init__(self, cur, postgres):
        self._cur, self._pg = cur, postgres

    def sql(self, comando, valores=()):
        """Executa e devolve as linhas como dicionários (lista vazia quando o comando não devolve nada)."""
        self._cur.execute(comando.replace('?', '%s') if self._pg else comando, tuple(valores))
        if not self._cur.description:
            return []
        nomes = [c[0] for c in self._cur.description]
        return [dict(zip(nomes, l)) for l in self._cur.fetchall()]


def _abrir(url):
    if url.startswith('sqlite:///'):
        if os.getenv('RENDER'):
            raise BancoIndisponivel('No Render o banco precisa ser PostgreSQL (EXP_BANCO_URL): o arquivo SQLite seria apagado a cada publicação.')
        con = sqlite3.connect(url[len('sqlite:///'):], timeout=15, isolation_level=None)
        con.execute('BEGIN IMMEDIATE')
        return con, False
    if not re.match(r'^postgres(ql)?://', url):
        raise BancoIndisponivel('O endereço do banco (EXP_BANCO_URL) não é de um PostgreSQL. Copie de novo a "Internal Database URL".')
    import psycopg
    return psycopg.connect(url, connect_timeout=10, options='-c lock_timeout=10000 -c statement_timeout=20000'), True


def _criar_tabelas(url, t, postgres):
    if url in _PRONTO:
        return
    if postgres:
        t.sql('SELECT pg_advisory_xact_lock(728411)')       # dois servidores subindo juntos não criam a mesma tabela ao mesmo tempo
    for c in _TABELAS:
        t.sql(c.replace('{id}', 'BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY' if postgres else 'INTEGER PRIMARY KEY AUTOINCREMENT'))


@contextmanager
def transacao():
    url = endereco()
    if not url:
        raise BancoIndisponivel(FALTA)
    try:
        con, postgres = _abrir(url)
    except BancoIndisponivel:
        raise
    except Exception as exc:                                # nunca mostra o endereço (tem a senha)
        raise BancoIndisponivel('Não consegui abrir o banco de dados agora (%s). Nada foi registrado; tente de novo em instantes.' % type(exc).__name__)
    try:
        t = _Transacao(con.cursor(), postgres)
        with _TRAVA if url not in _PRONTO else _nada():
            _criar_tabelas(url, t, postgres)
            if url not in _PRONTO:
                con.commit()
                _PRONTO.add(url)
                if not postgres:
                    con.execute('BEGIN IMMEDIATE')
        yield t
        con.commit()
    except Exception as exc:
        try:
            con.rollback()
        except Exception:
            pass
        if type(exc).__module__.split('.')[0] in ('psycopg', 'sqlite3'):
            raise BancoIndisponivel('O banco de dados não respondeu (%s). Nada foi registrado; tente de novo em instantes.' % type(exc).__name__)
        raise
    finally:
        con.close()


@contextmanager
def _nada():
    yield
