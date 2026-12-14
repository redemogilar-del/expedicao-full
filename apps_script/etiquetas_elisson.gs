// Acréscimo ao Apps Script "ML HUB MOGILAR — GOOGLE SHEETS" (o mesmo do EXP_SHEETS_URL): registro das etiquetas de envio
// geradas pela aba "Etiquetas Elisson" e bloqueio de etiqueta gerada de novo sem autorização.
//
// 1) No switch (b.acao) do doPost, acrescente (junto do 'etiquetas_geradas_registrar'):
//
//      case 'etiquetas_elisson_consultar':
//        r = etiquetasElissonConsultar_(b);
//        break;
//      case 'etiquetas_elisson_registrar':
//        r = etiquetasElissonRegistrar_(b);
//        break;
//
// 2) Cole as funções abaixo no final do Código.gs.
// 3) Implantar > Gerenciar implantações > lápis > Nova versão > Implantar (a URL não muda).
//
// A planilha passa a ter a aba "Etiquetas Elisson": UMA linha por etiqueta a cada vez que o arquivo é gerado (é um
// histórico: nada é apagado nem atualizado). Reimpressão autorizada fica com o nome de quem reimprimiu, de quem autorizou e o motivo (a data e hora da operação é a 1ª coluna). A aba é separada da "Etiquetas geradas" da aba UpSeller.
// As duas funções devolvem `ok: true` (o doPost só repassa o objeto; sem ele o site entende que a ação não existe).
// NOVO (09/12/2026): ainda precisa ser colado no Codigo.gs e publicado (Nova versão).

var EE_ABA_ = 'Etiquetas Elisson';
var EE_CAB_ = ['Data e hora', 'Tipo', 'Conta', 'Plataforma', 'Pedido', 'Nº do envio', 'Nº UpSeller', 'SKUs', 'Arquivo', 'Reimpresso por', 'Autorizado por', 'Motivo',
  'Pedido na Bling', 'Quantidade', 'Data de fechamento', 'Data de pagamento', 'Data de conferência', 'Nº pedido cancelado'];
var EE_GRAVA_ = 14;   // o site grava de A até N (Quantidade); de O em diante (datas, cancelado) quem preenche é o fechamento/pagamento — nunca sobrescreve
var EE_TIPOS_ = { GERADA: 'Gerada', REIMPRESSAO: 'Reimpressão autorizada' };

function eeAba_() {
  const ss = wb_();
  let sh = ss.getSheetByName(EE_ABA_);

  if (!sh) {
    sh = ss.insertSheet(EE_ABA_);
    sh.getRange(1, 1, 1, EE_CAB_.length).setValues([EE_CAB_]).setFontWeight('bold');
    sh.setFrozenRows(1);
  }

  return sh;
}

function eeTexto_(v, max) {
  const t = String(v === null || v === undefined ? '' : v).trim().slice(0, max || 200);
  return /^[=+\-@]/.test(t) ? "'" + t : t;       // nada vira fórmula
}

function eeQtd_(v) {
  const n = parseInt(v, 10);
  return n > 0 && n < 100000 ? n : '';
}

function eeChaves_(pedido, envio, upseller) {
  const k = [];
  if (String(pedido || '').trim()) k.push('P:' + String(pedido).trim().replace(/^'/, ''));
  if (String(envio || '').trim()) k.push('E:' + String(envio).trim().replace(/^'/, ''));
  if (String(upseller || '').trim()) k.push('U:' + String(upseller).trim().replace(/^'/, '').toUpperCase());
  return k;
}

// b.itens = [{pedido, envio, upseller}] -> {achados: {"<posição>": {primeira, ultima, vezes, autorizado_por, motivo}}}
// Uma etiqueta já foi gerada se qualquer registro anterior tem o mesmo pedido, o mesmo nº do envio ou o mesmo nº do UpSeller.
function etiquetasElissonConsultar_(b) {
  const itens = b.itens || [];

  if (!itens.length || itens.length > 300) {
    throw Error('Lista de etiquetas inválida.');
  }

  const sh = wb_().getSheetByName(EE_ABA_);
  const hist = {};

  if (sh && sh.getLastRow() >= 2) {
    sh.getRange(2, 1, sh.getLastRow() - 1, EE_CAB_.length).getDisplayValues().forEach(function (l) {
      const reg = { data: String(l[0]), tipo: String(l[1]), reimpresso_por: String(l[9]), autorizado_por: String(l[10]), motivo: String(l[11]) };
      eeChaves_(l[4], l[5], l[6]).forEach(function (k) { (hist[k] = hist[k] || []).push(reg); });
    });
  }

  const achados = {};

  itens.forEach(function (x, i) {
    const vistos = [];
    eeChaves_(x.pedido, x.envio, x.upseller).forEach(function (k) {
      (hist[k] || []).forEach(function (r) { if (vistos.indexOf(r) < 0) vistos.push(r); });
    });
    if (!vistos.length) return;
    const ult = vistos[vistos.length - 1];
    achados[String(i)] = { primeira: vistos[0].data, ultima: ult.data, vezes: vistos.length, reimpresso_por: ult.reimpresso_por, autorizado_por: ult.autorizado_por, motivo: ult.motivo };
  });

  return { ok: true, achados: achados };
}

// b.registros = [{tipo: GERADA|REIMPRESSAO, conta, plataforma, pedido, envio, upseller, skus, arquivo, autorizado_por, motivo, qtd}]
// ATUALIZADO (14/12/2026): colunas M..R (Pedido na Bling, Quantidade, datas de fechamento/pagamento/conferência, pedido cancelado).
function etiquetasElissonRegistrar_(b) {
  const regs = b.registros || [];

  if (!regs.length || regs.length > 300) {
    throw Error('Lista de etiquetas inválida.');
  }

  const linhas = [];
  const hora = Utilities.formatDate(new Date(), 'America/Sao_Paulo', 'dd/MM/yyyy HH:mm:ss');

  regs.forEach(function (x) {
    const tipo = EE_TIPOS_[String(x.tipo)];
    if (!tipo) throw Error('Tipo de registro inválido.');
    if (!eeChaves_(x.pedido, x.envio, x.upseller).length) return;       // sem nenhum número não há o que consultar depois
    const quem = eeTexto_(x.autorizado_por, 80), resp = eeTexto_(x.reimpresso_por, 80), motivo = eeTexto_(x.motivo, 300);
    if (x.tipo === 'REIMPRESSAO' && (quem.length < 2 || resp.length < 2 || motivo.length < 3)) throw Error('Reimpressão sem o nome de quem reimprimiu, de quem autorizou ou sem motivo.');
    linhas.push([hora, tipo, eeTexto_(x.conta, 20), eeTexto_(x.plataforma, 20), eeTexto_(x.pedido, 40), eeTexto_(x.envio, 40),
      eeTexto_(x.upseller, 40), eeTexto_(x.skus, 300), eeTexto_(x.arquivo, 80), x.tipo === 'REIMPRESSAO' ? resp : '', x.tipo === 'REIMPRESSAO' ? quem : '', x.tipo === 'REIMPRESSAO' ? motivo : '',
      '', eeQtd_(x.qtd)]);
  });

  if (!linhas.length) return { ok: true, gravados: 0 };

  const lock = LockService.getScriptLock();
  lock.waitLock(30000);

  try {
    const sh = eeAba_();
    const ini = sh.getLastRow() + 1;
    sh.getRange(ini, 1, linhas.length, 13).setNumberFormat('@');   // A..M texto: nada perde zeros (N = Quantidade fica número)
    sh.getRange(ini, 1, linhas.length, EE_GRAVA_).setValues(linhas);
    SpreadsheetApp.flush();
    return { ok: true, gravados: linhas.length };
  } finally {
    lock.releaseLock();
  }
}
