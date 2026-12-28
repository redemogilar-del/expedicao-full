// Acréscimo ao Apps Script da planilha "Banco de Dados ML Hub" (o mesmo do EXP_SHEETS_URL): memória da IA da aba Perguntas.
//
// 1) No switch (b.acao) do doPost, acrescente (junto do 'etiquetas_geradas_registrar'):
//
//      case 'ia_aprendizado_ler':
//        r = iaAprendizadoLer_();
//        break;
//      case 'ia_aprendizado_gravar':
//        r = iaAprendizadoGravar_(b);
//        break;
//      case 'ia_aprendizado_esquecer':
//        r = iaAprendizadoEsquecer_(b);
//        break;
//
// 2) Cole as funções abaixo no final do Código.gs.
// 3) Implantar > Gerenciar implantações > lápis > Nova versão > Implantar (a URL não muda).
//
// A aba "Aprendizado IA" é criada sozinha. Uma linha por ensinamento (Orientação) ou resposta enviada (Resposta).
// Dá para editar o texto direto na planilha; para a IA ignorar uma linha, escreva Não na coluna Ativo. Nada é apagado.

var IA_ABA_ = 'Aprendizado IA';
var IA_CAB_ = ['ID', 'Data e hora', 'Tipo', 'Vale para', 'SKU ou família', 'Anúncio', 'Conta', 'Pergunta do cliente', 'Orientação ou resposta', 'Origem', 'Rascunho da IA', 'Ativo'];
var IA_TIPOS_ = { ORIENTACAO: 'Orientação', RESPOSTA: 'Resposta' };
var IA_ESCOPOS_ = { sku: 'SKU', familia: 'Família', geral: 'Todos' };
var IA_ORIGENS_ = { IA_SEM_MUDANCA: 'IA sem mudança', IA_EDITADA: 'IA corrigida', MANUAL: 'Escrita à mão' };
var IA_MAX_RESPOSTAS_ = 600;

function iaTexto_(v, max) {
  const t = String(v === null || v === undefined ? '' : v).trim().slice(0, max);
  return /^[=+\-@]/.test(t) ? "'" + t : t;       // nada vira fórmula
}

function iaCodigo_(mapa, nome) {
  return Object.keys(mapa).filter(function (k) { return mapa[k] === String(nome).trim(); })[0] || '';
}

function iaAba_() {
  const ss = wb_();
  let sh = ss.getSheetByName(IA_ABA_);

  if (!sh) {
    sh = ss.insertSheet(IA_ABA_);
    sh.getRange(1, 1, 1, IA_CAB_.length).setValues([IA_CAB_]).setFontWeight('bold');
    sh.setFrozenRows(1);
  }

  return sh;
}

function iaAprendizadoLer_() {
  const sh = wb_().getSheetByName(IA_ABA_);

  if (!sh || sh.getLastRow() < 2) return { ok: true, linhas: [] };

  const todas = sh.getRange(2, 1, sh.getLastRow() - 1, IA_CAB_.length).getDisplayValues().filter(function (l) {
    return l[0] && l[8] && !/^n/i.test(String(l[11]).trim());
  }).map(function (l) {
    return { id: l[0], data: l[1], tipo: iaCodigo_(IA_TIPOS_, l[2]), escopo: iaCodigo_(IA_ESCOPOS_, l[3]), chave: l[4].replace(/^'/, ''), mlb: l[5],
      pergunta: l[7].replace(/^'/, ''), texto: l[8].replace(/^'/, ''), origem: iaCodigo_(IA_ORIGENS_, l[9]) };
  });
  const respostas = todas.filter(function (x) { return x.tipo === 'RESPOSTA'; }).slice(-IA_MAX_RESPOSTAS_);

  return { ok: true, linhas: todas.filter(function (x) { return x.tipo === 'ORIENTACAO'; }).concat(respostas) };
}

function iaLinhaDoId_(sh, id) {
  if (sh.getLastRow() < 2) return 0;
  const ids = sh.getRange(2, 1, sh.getLastRow() - 1, 1).getDisplayValues();
  for (let i = 0; i < ids.length; i++) if (ids[i][0] === id) return i + 2;
  return 0;
}

function iaComTrava_(f) {
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const r = f();
    SpreadsheetApp.flush();
    return r;
  } finally {
    lock.releaseLock();
  }
}

function iaId_(v) {
  if (!/^[0-9a-f]{16}$/.test(String(v))) throw Error('Identificação inválida.');
  return String(v);
}

function iaAprendizadoGravar_(b) {
  const x = b.registro || {}, id = iaId_(x.id);

  if (!IA_TIPOS_[x.tipo] || !IA_ESCOPOS_[x.escopo] || !String(x.texto || '').trim()) throw Error('Registro da IA inválido.');

  const linha = [id, Utilities.formatDate(new Date(), 'America/Sao_Paulo', 'dd/MM/yyyy HH:mm:ss'), IA_TIPOS_[x.tipo], IA_ESCOPOS_[x.escopo], iaTexto_(x.chave, 1000),
    iaTexto_(x.mlb, 30), iaTexto_(x.conta, 20), iaTexto_(x.pergunta, 1000), iaTexto_(x.texto, 2000), IA_ORIGENS_[x.origem] || '', iaTexto_(x.rascunho, 2000), 'Sim'];

  return iaComTrava_(function () {
    const sh = iaAba_(), n = iaLinhaDoId_(sh, id) || sh.getLastRow() + 1;
    sh.getRange(n, 1, 1, IA_CAB_.length).setNumberFormat('@').setValues([linha]);
    return { ok: true, linha: n };
  });
}

function iaAprendizadoEsquecer_(b) {
  const id = iaId_(b.id);

  return iaComTrava_(function () {
    const sh = iaAba_(), n = iaLinhaDoId_(sh, id);
    if (!n) throw Error('Esta orientação não está mais na planilha.');
    sh.getRange(n, IA_CAB_.length).setValue('Não');
    return { ok: true };
  });
}
