// Acréscimo ao Apps Script "ML HUB MOGILAR — GOOGLE SHEETS" (o mesmo do EXP_SHEETS_URL): registro das etiquetas de envio
// geradas pela aba "Etiquetas UpSeller" e bloqueio de etiqueta gerada de novo sem autorização.
//
// 1) No switch (b.acao) do doPost, acrescente (junto do 'etiquetas_registrar'):
//
//      case 'etiquetas_geradas_consultar':
//        r = etiquetasGeradasConsultar_(b);
//        break;
//      case 'etiquetas_geradas_registrar':
//        r = etiquetasGeradasRegistrar_(b);
//        break;
//
// 2) Cole as funções abaixo no final do Código.gs.
// 3) Implantar > Gerenciar implantações > lápis > Nova versão > Implantar (a URL não muda).
//
// A planilha passa a ter a aba "Etiquetas geradas": UMA linha por etiqueta a cada vez que o arquivo é gerado (é um
// histórico: nada é apagado nem atualizado). Reimpressão autorizada fica com o nome de quem autorizou e o motivo.
// As duas funções devolvem `ok: true` (o doPost só repassa o objeto; sem ele o site entende que a ação não existe).
// Colado no Codigo.gs da planilha Banco de Dados ML Hub em 07/12/2026 (implantação "V40 etiquetas geradas", versão 55).

var EG_ABA_ = 'Etiquetas geradas';
var EG_CAB_ = ['Data e hora', 'Tipo', 'Conta', 'Plataforma', 'Pedido', 'Nº do envio', 'Nº UpSeller', 'SKUs', 'Arquivo', 'Autorizado por', 'Motivo'];
var EG_TIPOS_ = { GERADA: 'Gerada', REIMPRESSAO: 'Reimpressão autorizada' };

function egAba_() {
  const ss = wb_();
  let sh = ss.getSheetByName(EG_ABA_);

  if (!sh) {
    sh = ss.insertSheet(EG_ABA_);
    sh.getRange(1, 1, 1, EG_CAB_.length).setValues([EG_CAB_]).setFontWeight('bold');
    sh.setFrozenRows(1);
  }

  return sh;
}

function egTexto_(v, max) {
  const t = String(v === null || v === undefined ? '' : v).trim().slice(0, max || 200);
  return /^[=+\-@]/.test(t) ? "'" + t : t;       // nada vira fórmula
}

function egChaves_(pedido, envio, upseller) {
  const k = [];
  if (String(pedido || '').trim()) k.push('P:' + String(pedido).trim().replace(/^'/, ''));
  if (String(envio || '').trim()) k.push('E:' + String(envio).trim().replace(/^'/, ''));
  if (String(upseller || '').trim()) k.push('U:' + String(upseller).trim().replace(/^'/, '').toUpperCase());
  return k;
}

// b.itens = [{pedido, envio, upseller}] -> {achados: {"<posição>": {primeira, ultima, vezes, autorizado_por, motivo}}}
// Uma etiqueta já foi gerada se qualquer registro anterior tem o mesmo pedido, o mesmo nº do envio ou o mesmo nº do UpSeller.
function etiquetasGeradasConsultar_(b) {
  const itens = b.itens || [];

  if (!itens.length || itens.length > 300) {
    throw Error('Lista de etiquetas inválida.');
  }

  const sh = wb_().getSheetByName(EG_ABA_);
  const hist = {};

  if (sh && sh.getLastRow() >= 2) {
    sh.getRange(2, 1, sh.getLastRow() - 1, EG_CAB_.length).getDisplayValues().forEach(function (l) {
      const reg = { data: String(l[0]), tipo: String(l[1]), autorizado_por: String(l[9]), motivo: String(l[10]) };
      egChaves_(l[4], l[5], l[6]).forEach(function (k) { (hist[k] = hist[k] || []).push(reg); });
    });
  }

  const achados = {};

  itens.forEach(function (x, i) {
    const vistos = [];
    egChaves_(x.pedido, x.envio, x.upseller).forEach(function (k) {
      (hist[k] || []).forEach(function (r) { if (vistos.indexOf(r) < 0) vistos.push(r); });
    });
    if (!vistos.length) return;
    const ult = vistos[vistos.length - 1];
    achados[String(i)] = { primeira: vistos[0].data, ultima: ult.data, vezes: vistos.length, autorizado_por: ult.autorizado_por, motivo: ult.motivo };
  });

  return { ok: true, achados: achados };
}

// b.registros = [{tipo: GERADA|REIMPRESSAO, conta, plataforma, pedido, envio, upseller, skus, arquivo, autorizado_por, motivo}]
function etiquetasGeradasRegistrar_(b) {
  const regs = b.registros || [];

  if (!regs.length || regs.length > 300) {
    throw Error('Lista de etiquetas inválida.');
  }

  const linhas = [];
  const hora = Utilities.formatDate(new Date(), 'America/Sao_Paulo', 'dd/MM/yyyy HH:mm:ss');

  regs.forEach(function (x) {
    const tipo = EG_TIPOS_[String(x.tipo)];
    if (!tipo) throw Error('Tipo de registro inválido.');
    if (!egChaves_(x.pedido, x.envio, x.upseller).length) return;       // sem nenhum número não há o que consultar depois
    const quem = egTexto_(x.autorizado_por, 80), motivo = egTexto_(x.motivo, 300);
    if (x.tipo === 'REIMPRESSAO' && (quem.length < 2 || motivo.length < 3)) throw Error('Reimpressão sem nome de quem autorizou ou sem motivo.');
    linhas.push([hora, tipo, egTexto_(x.conta, 20), egTexto_(x.plataforma, 20), egTexto_(x.pedido, 40), egTexto_(x.envio, 40),
      egTexto_(x.upseller, 40), egTexto_(x.skus, 300), egTexto_(x.arquivo, 80), x.tipo === 'REIMPRESSAO' ? quem : '', x.tipo === 'REIMPRESSAO' ? motivo : '']);
  });

  if (!linhas.length) return { ok: true, gravados: 0 };

  const lock = LockService.getScriptLock();
  lock.waitLock(30000);

  try {
    const sh = egAba_();
    sh.getRange(sh.getLastRow() + 1, 1, linhas.length, EG_CAB_.length).setNumberFormat('@').setValues(linhas);   // tudo texto: nada perde zeros
    SpreadsheetApp.flush();
    return { ok: true, gravados: linhas.length };
  } finally {
    lock.releaseLock();
  }
}
