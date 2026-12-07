// Teste do Apps Script das etiquetas (apps_script/etiquetas.gs) com uma planilha simulada: nada de Google de verdade.
const fs = require('fs'), assert = require('assert');
class Faixa {
  constructor(sh, r, c, nr, nc) { this.sh = sh; this.r = r; this.c = c; this.nr = nr; this.nc = nc; }
  setValues(v) { for (let i = 0; i < v.length; i++) for (let j = 0; j < v[i].length; j++) { this.sh.d[(this.r + i) + ',' + (this.c + j)] = v[i][j]; } this.sh.max = Math.max(this.sh.max, this.r + v.length - 1); return this; }
  getValues() { const o = []; for (let i = 0; i < this.nr; i++) { const l = []; for (let j = 0; j < this.nc; j++) { const x = this.sh.d[(this.r + i) + ',' + (this.c + j)]; l.push(x === undefined ? '' : x); } o.push(l); } return o; }
  getDisplayValues() { return this.getValues().map(l => l.map(String)); }
  setNumberFormat(f) { if (f === '@') this.sh.texto.add(this.c); return this; }
  setFontWeight() { return this; } setBackground() { return this; } setFontColor() { return this; }
}
class Aba {
  constructor(nome) { this.nome = nome; this.d = {}; this.max = 0; this.charts = []; this.texto = new Set(); }
  getLastRow() { return this.max; }
  getRange(r, c, nr = 1, nc = 1) { return new Faixa(this, r, c, nr, nc); }
  clear() { this.d = {}; this.max = 0; return this; }
  setFrozenRows() {} getCharts() { return this.charts; } removeChart(c) { this.charts = this.charts.filter(x => x !== c); }
  insertChart(c) { this.charts.push(c); }
  newChart() { const o = { opts: {}, ranges: [] }; const b = { setChartType: t => { o.tipo = t; return b; }, addRange: r => { o.ranges.push(r); return b; }, setNumHeaders: () => b, setOption: (k, v) => { o.opts[k] = v; return b; }, setPosition: () => b, build: () => o }; return b; }
  linhas() { const o = []; for (let i = 1; i <= this.max; i++) { const l = []; for (let j = 1; j < 40; j++) { if (this.d[i + ',' + j] !== undefined) l[j - 1] = this.d[i + ',' + j]; } o.push(l); } return o; }
}
const abas = {};
global.wb_ = () => ({ getSheetByName: n => abas[n] || null, insertSheet: n => (abas[n] = new Aba(n)), deleteSheet: s => delete abas[s.nome] });
global.aba_ = (n, cab) => { if (!abas[n]) { abas[n] = new Aba(n); abas[n].getRange(1, 1, 1, cab.length).setValues([cab]); } return abas[n]; };
global.Utilities = { formatDate: (d, tz, f) => f.startsWith('yyyy') ? '2026-10-29' : '29/10/2026 16:00' };
global.LockService = { getScriptLock: () => ({ waitLock() {}, releaseLock() {} }) };
// ---- etiquetas (apps_script/etiquetas.gs): uma linha por pedido, marcar de novo atualiza
global.SpreadsheetApp = { flush() {} };
eval(fs.readFileSync(__dirname + '/../apps_script/etiquetas.gs', 'utf8') + '\nglobalThis.etiquetasRegistrar_ = etiquetasRegistrar_; globalThis.etiquetasLer_ = etiquetasLer_;');
let e1 = etiquetasRegistrar_({ registros: [{ conta: 'ML19', pedido: '111', envio_id: '9', sku: 'A_1', quantidade: 2, situacao: 'GERADA' }, { conta: 'ML44', pedido: '111', sku: 'B', quantidade: 1, situacao: 'GERADA' }, { conta: 'XX', pedido: '5', situacao: 'GERADA' }] });
assert.deepStrictEqual(e1, { gravados: 2, atualizados: 0 });
e1 = etiquetasRegistrar_({ registros: [{ conta: 'ML19', pedido: '111', sku: 'A_1', quantidade: 2, situacao: 'CANCELADA' }, { conta: 'ML19', pedido: '222', sku: 'C', quantidade: 3, situacao: 'GERADA' }] });
assert.deepStrictEqual(e1, { gravados: 1, atualizados: 1 });
assert.strictEqual(abas['Etiquetas'].linhas().length, 4);              // cabeçalho + 3 (sem repetir o 111 do ML19)
const lido = etiquetasLer_({ conta: 'ML19', pedidos: ['111', '222', '333'] }).etiquetas;
assert.deepStrictEqual(Object.keys(lido).sort(), ['111', '222']);
assert.strictEqual(lido['111'].situacao, 'CANCELADA');
assert.strictEqual(lido['222'].situacao, 'GERADA');
assert.deepStrictEqual(Object.keys(etiquetasLer_({ conta: 'ML44', pedidos: ['111'] }).etiquetas), ['111']);

// ---- pausas por SKU (apps_script/pausas_sku.gs): uma linha por SKU enquanto pausado; reativar fecha a mesma linha
eval(fs.readFileSync(__dirname + '/../apps_script/pausas_sku.gs', 'utf8') + '\nglobalThis.pausasRegistrar_ = pausasRegistrar_; globalThis.pausasLer_ = pausasLer_; globalThis.pausasUpseller_ = pausasUpseller_;');
assert.throws(() => pausasRegistrar_({ tipo: 'pausa', sku: 'GR_25KG', ok: 1, erros: 0, contas: ['ML19'], motivo: 'OUTRO' }));
assert.throws(() => pausasRegistrar_({ tipo: 'pausa', sku: 'GR_25KG', ok: 1, erros: 0, contas: ['ML19'], motivo: 'FALTA_ESTOQUE', previsao: '' }));
let p1 = pausasRegistrar_({ tipo: 'pausa', sku: 'GR_25KG', ok: 5, erros: 2, contas: ['ML19'], motivo: 'FALTA_ESTOQUE', previsao: '2026-12-01' });
assert.deepStrictEqual([p1.nova, p1.situacao, p1.linha], [true, 'Pausado', 2]);
const ps = abas['Pausas por SKU'];
assert.deepStrictEqual(ps.linhas()[0].slice(0, 6), ['SKU', 'Pausados', 'Com erro ao pausar', 'Data da atualização', 'Motivo', 'Previsão de chegada (reativar)']);
p1 = pausasRegistrar_({ tipo: 'pausa', sku: 'gr_25kg', ok: 2, erros: 0, contas: ['ML44'], motivo: 'FALTA_ESTOQUE', previsao: '2026-12-05' });   // mesmo SKU (maiúsculas não importam): soma na mesma linha
assert.deepStrictEqual([p1.nova, p1.linha], [false, 2]);
let l2 = ps.linhas()[1];
assert.deepStrictEqual([l2[0], l2[1], l2[2], l2[4], l2[5], l2[9], l2[10]], ['GR_25KG', 7, 0, 'Falta de estoque', '05/12/2026', 'Pausado', 'ML19, ML44']);
pausasRegistrar_({ tipo: 'pausa', sku: '=CMD', ok: 1, erros: 0, contas: ['ML19'], motivo: 'DESCONTINUADO', previsao: '2026-12-01' });
assert.deepStrictEqual([ps.linhas()[2][0], ps.linhas()[2][4], ps.linhas()[2][5]], ["'=CMD", 'Produto descontinuado', '']);   // nada vira fórmula; descontinuado não tem previsão
let lidas = pausasLer_().pausas;
assert.deepStrictEqual(lidas.map(x => x.sku), ['=CMD', 'GR_25KG']);
assert.strictEqual(lidas[1].previsao, '05/12/2026');
let r1 = pausasRegistrar_({ tipo: 'reativacao', sku: 'GR_25KG', ok: 6, erros: 1, contas: ['ML19'] });
assert.deepStrictEqual([r1.linha, r1.situacao], [2, 'Reativado em parte']);
r1 = pausasRegistrar_({ tipo: 'reativacao', sku: 'GR_25KG', ok: 1, erros: 0, contas: ['ML19'] });
l2 = ps.linhas()[1];
assert.deepStrictEqual([r1.linha, l2[6], l2[7], l2[8], l2[9], l2[1]], [2, '29/10/2026 16:00', 7, 0, 'Reativado', 7]);
assert.deepStrictEqual(pausasLer_().pausas.map(x => x.sku), ['=CMD']);
p1 = pausasRegistrar_({ tipo: 'pausa', sku: 'GR_25KG', ok: 3, erros: 0, contas: ['ML19'], motivo: 'DESCONTINUADO' });     // pausa nova depois de reativado: outra linha
assert.deepStrictEqual([p1.nova, p1.linha, ps.linhas()[3][1]], [true, 4, 3]);
r1 = pausasRegistrar_({ tipo: 'reativacao', sku: 'SEM_PAUSA', ok: 2, erros: 0, contas: ['ML44'] });          // reativado sem pausa anotada: linha só com a reativação
assert.deepStrictEqual([r1.nova, ps.linhas()[4][1], ps.linhas()[4][7], ps.linhas()[4][9]], [true, '', 2, 'Reativado']);

// pausas feitas pelo UpSeller: só anota (sem contar anúncios), vários SKUs de uma vez, sem repetir
assert.throws(() => pausasUpseller_({ skus: [], motivo: 'DESCONTINUADO' }));
assert.throws(() => pausasUpseller_({ skus: ['X'], motivo: 'FALTA_ESTOQUE' }));            // sem data prevista
let u1 = pausasUpseller_({ skus: ['UP_A', 'up_a', ' UP_B ', '=CMD'], contas: ['SHOPEE', 'OUTRA'], motivo: 'FALTA_ESTOQUE', previsao: '2026-12-10' });
assert.deepStrictEqual([u1.registrados, u1.novas], [3, 2]);                                  // UP_A repetido conta uma vez; =CMD já estava pausado
const linhaDe = sku => ps.linhas().find(l => String(l[0]).replace(/^'/, '').toUpperCase() === sku);
let la = linhaDe('UP_A');
assert.deepStrictEqual([la[1], la[2], la[4], la[5], la[9], la[10]], ['', 0, 'Falta de estoque', '10/12/2026', 'Pausado', 'SHOPEE, UpSeller']);
let lc = linhaDe('=CMD');
assert.deepStrictEqual([lc[1], lc[4], lc[10]], [1, 'Falta de estoque', 'ML19, SHOPEE, UpSeller']);   // mantém os já contados pelo site
assert.ok(pausasLer_().pausas.some(x => x.sku === 'UP_B' && x.contas === 'SHOPEE, UpSeller'));
// ---- etiquetas geradas (apps_script/etiquetas_geradas.gs): histórico, casa por pedido, envio ou nº UpSeller
eval(fs.readFileSync(__dirname + '/../apps_script/etiquetas_geradas.gs', 'utf8') + '\nglobalThis.etiquetasGeradasConsultar_ = etiquetasGeradasConsultar_; globalThis.etiquetasGeradasRegistrar_ = etiquetasGeradasRegistrar_;');
assert.deepStrictEqual(etiquetasGeradasConsultar_({ itens: [{ pedido: '2000099' }] }), { ok: true, achados: {} });      // o doPost repassa o objeto: precisa do ok      // aba ainda não existe
assert.throws(() => etiquetasGeradasConsultar_({ itens: [] }));
let g1 = etiquetasGeradasRegistrar_({ registros: [
  { tipo: 'GERADA', conta: 'ML44', plataforma: 'ML', pedido: '2000099', envio: '48648402000', upseller: 'UP51AX068900', skus: 'VP40 x1', arquivo: 'grande_07-12-2026_14-00.pdf', autorizado_por: 'ignorado', motivo: 'ignorado' },
  { tipo: 'GERADA', plataforma: 'TIKTOK', upseller: 'UP51AX068903', skus: '=HYPERLINK("x")' },
  { tipo: 'GERADA', plataforma: 'TIKTOK' }] });                                                    // sem nenhum número: não entra
assert.deepStrictEqual(g1, { ok: true, gravados: 2 });
const eg = abas['Etiquetas geradas'];
assert.deepStrictEqual(eg.linhas()[0].slice(0, 3), ['Data e hora', 'Tipo', 'Conta']);
assert.deepStrictEqual([eg.linhas()[1][1], eg.linhas()[1][9], eg.linhas()[1][10]], ['Gerada', '', '']);       // gerada normal não leva autorização
assert.strictEqual(eg.linhas()[2][7], "'=HYPERLINK(\"x\")");                                                    // nada vira fórmula
assert.throws(() => etiquetasGeradasRegistrar_({ registros: [{ tipo: 'REIMPRESSAO', pedido: '2000099', autorizado_por: 'Maria', motivo: '' }] }));
assert.throws(() => etiquetasGeradasRegistrar_({ registros: [{ tipo: 'OUTRO', pedido: '1' }] }));
etiquetasGeradasRegistrar_({ registros: [{ tipo: 'REIMPRESSAO', conta: 'ML44', pedido: '2000099', envio: '48648402000', autorizado_por: 'Maria', motivo: 'Rasgou' }] });
assert.deepStrictEqual([eg.linhas()[3][1], eg.linhas()[3][9], eg.linhas()[3][10]], ['Reimpressão autorizada', 'Maria', 'Rasgou']);
const ach = etiquetasGeradasConsultar_({ itens: [{ pedido: '2000099' }, { envio: '48648402000' }, { upseller: 'up51ax068903' }, { pedido: '777', envio: '1', upseller: 'UPX' }, { envio: '48648402000', pedido: '2000099' }] }).achados;
assert.deepStrictEqual(Object.keys(ach).sort(), ['0', '1', '2', '4']);
assert.deepStrictEqual([ach['0'].vezes, ach['0'].autorizado_por, ach['0'].motivo], [2, 'Maria', 'Rasgou']);
assert.strictEqual(ach['4'].vezes, 2);                                                         // mesmo registro casando por pedido e envio conta uma vez
assert.strictEqual(ach['2'].vezes, 1);

console.log('apps script OK');
