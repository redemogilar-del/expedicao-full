// Acréscimo ao Apps Script "ML HUB MOGILAR — GOOGLE SHEETS" (o mesmo das Etiquetas Elisson): liga cada etiqueta do Elisson
// ao pedido de venda que a equipe lança no Bling e marca o pedido cancelado. NO BLING É SÓ LEITURA: nada é criado nem alterado lá.
//
// Como a equipe lança hoje: um pedido de venda por lote para o cliente "Elisson Primo do Thiago", com os nºs UpSeller
// (UP2REA…) de cada etiqueta na "Observações internas". A rotina lê esses pedidos pela API v3 do Bling (usa o mesmo login
// da planilha, blingToken_ do BlingCusto.gs) e grava na aba "Etiquetas Elisson":
//   M "Pedido na Bling"     = nº do pedido do Bling que tem o nº UpSeller da linha;
//   R "Nº pedido cancelado" = o mesmo nº, quando aquele pedido está Cancelado no Bling.
// Só preenche célula vazia em M (nunca troca um número já gravado); R é refeito a cada rodada.
//
// Instalação: colar no final do Codigo.gs, salvar, rodar elissonBlingVincular uma vez pelo editor (confere no registro)
// e depois elissonBlingInstalar (roda sozinho a cada hora). Não precisa nova implantação: não é chamado pelo site.
// NOVO (14/12/2026). Já colado no Codigo.gs e agendado (a cada hora). O aplicativo "Planilha Custo" do Bling ganhou os
// escopos Pedidos de Venda (ver/gerenciar/lançar contas) e Contas a Receber (ver/gerenciar/baixar) e a planilha foi reconectada.
// 1ª rodada: 3 pedidos lidos, 23 etiquetas ligadas ao 1033456.

var EB_CLIENTE_ = 'elisson primo do thiago';
var EB_API_ = 'https://api.bling.com.br/Api/v3';
var EB_CANCELADO_ = 12;          // id padrão da situação "Cancelado" no Bling
var EB_DIAS_ = 45;               // olha pedidos do Bling desde a etiqueta mais antiga sem nº (no máximo 45 dias atrás)

function ebGet_(caminho) {
  for (var tentativa = 0; tentativa < 4; tentativa++) {
    Utilities.sleep(400);        // limite do Bling: 3 pedidos por segundo
    var r = UrlFetchApp.fetch(EB_API_ + caminho, {
      headers: { Authorization: 'Bearer ' + blingToken_(), Accept: 'application/json' },
      muteHttpExceptions: true
    });
    var cod = r.getResponseCode();
    if (cod === 429) { Utilities.sleep(1500); continue; }
    if (cod !== 200) throw new Error('Bling respondeu ' + cod + ' em ' + caminho.split('?')[0] + ': ' + r.getContentText().slice(0, 200));
    return JSON.parse(r.getContentText());
  }
  throw new Error('Bling ocupado (429) em ' + caminho.split('?')[0]);
}

function ebData_(s) {             // "dd/MM/yyyy HH:mm:ss" -> Date
  var m = String(s || '').match(/^(\d{2})\/(\d{2})\/(\d{4})/);
  return m ? new Date(+m[3], +m[2] - 1, +m[1]) : null;
}

// Pedidos do Elisson no Bling desde `desde`: {UP2REA…: {numero, cancelado}} + lista de nºs UpSeller vistos.
function ebPedidosBling_(desde) {
  var ini = Utilities.formatDate(desde, 'America/Sao_Paulo', 'yyyy-MM-dd');
  var mapa = {}, pedidos = 0;
  for (var pagina = 1; pagina <= 30; pagina++) {
    var lista = ebGet_('/pedidos/vendas?pagina=' + pagina + '&limite=100&dataInicial=' + ini).data || [];
    lista.forEach(function (p) {
      if (String((p.contato || {}).nome || '').trim().toLowerCase() !== EB_CLIENTE_) return;
      var d = ebGet_('/pedidos/vendas/' + p.id).data || {};
      var ups = String(d.observacoesInternas || '').toUpperCase().match(/UP2REA\d+/g) || [];
      var canc = ((d.situacao || p.situacao || {}).id) === EB_CANCELADO_;
      pedidos++;
      ups.forEach(function (u) {
        var atual = mapa[u];
        if (!atual || (atual.cancelado && !canc)) mapa[u] = { numero: String(d.numero || p.numero), cancelado: canc };  // pedido ativo vale mais que cancelado
      });
    });
    if (lista.length < 100) break;
  }
  return { mapa: mapa, pedidos: pedidos };
}

function elissonBlingVincular() {
  var sh = wb_().getSheetByName(EE_ABA_);
  if (!sh || sh.getLastRow() < 2) return;
  var n = sh.getLastRow() - 1;
  var dados = sh.getRange(2, 1, n, 18).getDisplayValues();

  var maisAntiga = null;
  dados.forEach(function (l) {
    if (!String(l[6]).trim() || String(l[12]).trim()) return;           // sem nº UpSeller ou já ligado
    var d = ebData_(l[0]);
    if (d && (!maisAntiga || d < maisAntiga)) maisAntiga = d;
  });
  var limite = new Date(Date.now() - EB_DIAS_ * 864e5);
  var desde = maisAntiga ? new Date(Math.max(limite.getTime(), maisAntiga.getTime() - 3 * 864e5)) : new Date(Date.now() - 10 * 864e5);

  var r = ebPedidosBling_(desde);
  var colM = [], colR = [], ligadas = 0, canceladas = 0, semPedido = [];
  var vistos = {};
  dados.forEach(function (l) {
    var up = String(l[6]).trim().replace(/^'/, '').toUpperCase();
    var achado = up ? r.mapa[up] : null;
    var m = String(l[12]).trim();
    if (!m && achado) { m = achado.numero; ligadas++; }
    colM.push([m]);
    var canc = achado && achado.cancelado && achado.numero === m ? achado.numero : String(l[17]).trim();
    if (achado && !achado.cancelado && String(l[17]).trim() === achado.numero) canc = '';     // pedido foi reativado
    if (canc && !String(l[17]).trim()) canceladas++;
    colR.push([canc]);
    if (up) vistos[up] = true;
    if (up && !m && ebData_(l[0]) && ebData_(l[0]) >= desde) semPedido.push(up);
  });

  var lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    var atual = sh.getRange(2, 1, n, 1).getDisplayValues();               // a aba pode ter ganhado linhas enquanto o Bling era lido
    if (atual.length !== n || String(atual[n - 1][0]) !== String(dados[n - 1][0])) n = Math.min(n, atual.length);
    sh.getRange(2, 13, n, 1).setNumberFormat('@').setValues(colM.slice(0, n));
    sh.getRange(2, 18, n, 1).setNumberFormat('@').setValues(colR.slice(0, n));
    SpreadsheetApp.flush();
  } finally {
    lock.releaseLock();
  }

  var soNoBling = Object.keys(r.mapa).filter(function (u) { return !vistos[u]; });
  Logger.log('Pedidos do Elisson lidos no Bling: %s. Etiquetas ligadas agora: %s. Canceladas marcadas: %s.', r.pedidos, ligadas, canceladas);
  Logger.log('Etiquetas sem pedido no Bling (%s): %s', semPedido.length, semPedido.join(', '));
  Logger.log('No Bling sem etiqueta gerada no site (%s): %s', soNoBling.length, soNoBling.join(', '));
  return { pedidos: r.pedidos, ligadas: ligadas, canceladas: canceladas, semPedido: semPedido, soNoBling: soNoBling };
}

function elissonBlingInstalar() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'elissonBlingVincular') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('elissonBlingVincular').timeBased().everyHours(1).create();
  Logger.log('Agendado: elissonBlingVincular a cada hora.');
}
