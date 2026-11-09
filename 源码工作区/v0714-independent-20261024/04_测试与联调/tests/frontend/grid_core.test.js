/* 格子填课表（0.9.14）：toggle / 合并 / 双向转换 / 边界 */
const test = require('node:test');
const assert = require('node:assert');
const core = require('../../../03_前端/web_ui_probe/schedule_core.js');

test('createGrid 初始全空', () => {
  const g = core.createGrid();
  assert.strictEqual(core.countBusy(g), 0);
  assert.strictEqual(Object.keys(g).length, 7 * core.GRID_HOURS.length);
});

test('toggleCell 切换并生成新对象', () => {
  const g0 = core.createGrid();
  const g1 = core.toggleCell(g0, 1, 8);
  assert.strictEqual(g1['1-8'], true);
  assert.strictEqual(g0['1-8'], false); // 不可变
  const g2 = core.toggleCell(g1, 1, 8);
  assert.strictEqual(g2['1-8'], false);
});

test('setCell 非法格子忽略', () => {
  const g = core.createGrid();
  const g2 = core.setCell(g, 9, 8, true);   // 星期越界
  const g3 = core.setCell(g2, 1, 23, true); // 小时越界
  assert.strictEqual(core.countBusy(g3), 0);
});

test('gridToEntries 合并连续小时', () => {
  let g = core.createGrid();
  g = core.setCell(g, 1, 8, true);
  g = core.setCell(g, 1, 9, true);
  const entries = core.gridToEntries(g);
  assert.strictEqual(entries.length, 1);
  assert.strictEqual(entries[0].start, '08:00');
  assert.strictEqual(entries[0].end, '10:00');
  assert.strictEqual(entries[0].course, '有课');
  assert.strictEqual(entries[0].weekday, 1);
});

test('gridToEntries 不连续的小时分开成条', () => {
  let g = core.createGrid();
  g = core.setCell(g, 2, 8, true);
  g = core.setCell(g, 2, 10, true);
  const entries = core.gridToEntries(g);
  assert.strictEqual(entries.length, 2);
  assert.strictEqual(entries[0].end, '09:00');
  assert.strictEqual(entries[1].start, '10:00');
});

test('gridToEntries 跨天不合并', () => {
  let g = core.createGrid();
  g = core.setCell(g, 1, 8, true);
  g = core.setCell(g, 2, 8, true);
  const entries = core.gridToEntries(g);
  assert.strictEqual(entries.length, 2);
  assert.deepStrictEqual(entries.map((e) => e.weekday), [1, 2]);
});

test('gridToEntries 尾格到 GRID_END_HOUR', () => {
  let g = core.createGrid();
  g = core.setCell(g, 7, core.GRID_END_HOUR - 1, true);
  const entries = core.gridToEntries(g);
  assert.strictEqual(entries.length, 1);
  assert.strictEqual(entries[0].end, `${core.GRID_END_HOUR}:00`);
});

test('entriesToGrid 反向转换（含跨小时课程）', () => {
  const g = core.entriesToGrid([
    { course: '高数', weekday: 1, start: '08:00', end: '10:00' },
  ]);
  assert.strictEqual(g['1-8'], true);
  assert.strictEqual(g['1-9'], true);
  assert.strictEqual(g['1-10'], false);
});

test('entriesToGrid 半小时边界覆盖', () => {
  const g = core.entriesToGrid([
    { course: '英语', weekday: 3, start: '09:30', end: '11:15' },
  ]);
  // 09:30-11:15 覆盖 9/10 点整格，也压到 11 点格子的前 15 分钟 → 11 点也算忙
  assert.strictEqual(g['3-9'], true);
  assert.strictEqual(g['3-10'], true);
  assert.strictEqual(g['3-8'], false);
  assert.strictEqual(g['3-11'], true);
});

test('entriesToGrid 非法输入不崩', () => {
  const g = core.entriesToGrid([
    { weekday: 9, start: 'x', end: 'y' },
    { weekday: 1, start: '10:00', end: '09:00' },
    {},
  ]);
  assert.strictEqual(core.countBusy(g), 0);
});

test('roundtrip：格子→条目→格子', () => {
  let g = core.createGrid();
  g = core.setCell(g, 4, 14, true);
  g = core.setCell(g, 4, 15, true);
  g = core.setCell(g, 5, 8, true);
  const entries = core.gridToEntries(g);
  const g2 = core.entriesToGrid(entries);
  assert.strictEqual(g2['4-14'], true);
  assert.strictEqual(g2['4-15'], true);
  assert.strictEqual(g2['5-8'], true);
  assert.strictEqual(core.countBusy(g2), 3);
});

test('hourLabel 格式', () => {
  assert.strictEqual(core.hourLabel(8), '08:00–09:00');
  assert.strictEqual(core.hourLabel(21), '21:00–22:00');
});
