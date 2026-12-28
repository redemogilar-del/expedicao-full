// Teste do Apps Script apps_script/ia_aprendizado.gs com a planilha simulada.
const fs = require('fs'), assert = require('assert');
const abas = {};
const limpo = v => String(v).replace(/^'/, '');      // o Sheets mostra o valor sem o apóstrofo
function nova(nome) {
  const v = [];
  return (abas[nome] = { v, setFrozenRows() {}, getLastRow: () => v.length, getRange: (l, c, n = 1, m = 1) => ({
    setFontWeight() { return this; }, setNumberFormat() { return this; },
    setValues(d) { d.forEach((x, i) => { v[l - 1 + i] = x.slice(); }); return this; }, setValue(x) { v[l - 1][c - 1] = x; return this; },
    getDisplayValues: () => v.slice(l - 1, l - 1 + n).map(x => x.slice(c - 1, c - 1 + m).map(limpo)) }) });
}
global.wb_ = () => ({ getSheetByName: n => abas[n] || null, insertSheet: nova });
global.Utilities = { formatDate: () => '28/12/2026 10:00:00' };
global.SpreadsheetApp = { flush() {} };
let travas = 0;
global.LockService = { getScriptLock: () => ({ waitLock() { travas++; }, releaseLock() { travas--; } }) };
eval(fs.readFileSync(__dirname + '/../apps_script/ia_aprendizado.gs', 'utf8') + '\nglobalThis.ler = iaAprendizadoLer_; globalThis.gravar = iaAprendizadoGravar_; globalThis.esquecer = iaAprendizadoEsquecer_;');

const reg = (id, x) => ({ registro: Object.assign({ id: id.repeat(16), tipo: 'ORIENTACAO', escopo: 'sku', chave: '@BC_1', mlb: 'MLB1', conta: 'ML19', pergunta: 'vem cola?', texto: 'Não vem cola.' }, x) });
assert.deepStrictEqual(ler(), { ok: true, linhas: [] });                    // sem a aba: vazio, sem erro
assert.strictEqual(gravar(reg('a')).ok, true);
gravar(reg('a', { texto: '=SOMA(1)' }));                                    // mesmo ID atualiza a linha; fórmula vira texto
gravar(reg('b', { tipo: 'RESPOSTA', origem: 'IA_EDITADA', rascunho: 'x' }));
assert.strictEqual(abas['Aprendizado IA'].v.length, 3);
assert.strictEqual(abas['Aprendizado IA'].v[1][8], "'=SOMA(1)");
const l = ler().linhas;
assert.deepStrictEqual(l.map(x => [x.tipo, x.escopo, x.chave, x.origem]), [['ORIENTACAO', 'sku', '@BC_1', ''], ['RESPOSTA', 'sku', '@BC_1', 'IA_EDITADA']]);
assert.strictEqual(esquecer({ id: 'a'.repeat(16) }).ok, true);
assert.deepStrictEqual(ler().linhas.map(x => x.tipo), ['RESPOSTA']);        // continua na planilha, só não é usada
assert.strictEqual(abas['Aprendizado IA'].v.length, 3);
assert.throws(() => esquecer({ id: 'c'.repeat(16) }));
assert.throws(() => gravar(reg('a', { id: 'x' })));
assert.throws(() => gravar(reg('a', { tipo: 'OUTRO' })));
assert.throws(() => gravar(reg('a', { texto: ' ' })));
assert.strictEqual(travas, 0);
console.log('aprendizado apps script OK');
