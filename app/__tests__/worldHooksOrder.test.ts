/**
 * 世界页渲染回归护栏：组件顶层 hooks 不得出现在 early return 之后。
 *
 * 实机教训（2026-12-22 V3）：RelationsView 在 `if (status === 'loading') return ...`
 * 之后调用 `useMemo` 计算 satellites，loading → ready 时 hook 数量变化触发 React
 * 「Rendered more hooks than during the previous render」异常，release 包直接闪退回桌面。
 */

import fs from 'fs';
import path from 'path';

const WORLD_DIR = path.join(__dirname, '..', 'src', 'features', 'world');

/** 提取函数名对应的函数体（花括号配对，忽略字符串与注释里的括号干扰）。 */
function extractFunctions(source: string): Array<{ name: string; body: string }> {
  const cleaned = source
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/\/\/.*$/gm, '')
    .replace(/'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|`(?:\\.|[^`\\])*`/g, '""');

  const out: Array<{ name: string; body: string }> = [];
  const re = /(?:export\s+default\s+)?function\s+([A-Z]\w*)\s*\([^)]*\)[^{]*\{/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(cleaned)) !== null) {
    const start = m.index + m[0].length;
    let depth = 1;
    let i = start;
    for (; i < cleaned.length && depth > 0; i++) {
      if (cleaned[i] === '{') depth++;
      else if (cleaned[i] === '}') depth--;
    }
    out.push({ name: m[1], body: cleaned.slice(start, i - 1) });
  }
  return out;
}

describe('world 组件 hooks 顺序护栏', () => {
  const files = fs.readdirSync(WORLD_DIR).filter((f) => f.endsWith('.tsx'));

  it('覆盖到 RelationsView / LifeView / WorldDashboard 等世界页组件', () => {
    expect(files).toEqual(
      expect.arrayContaining(['RelationsView.tsx', 'LifeView.tsx', 'WorldDashboard.tsx', 'NowView.tsx']),
    );
  });

  for (const file of files) {
    it(`${file} 中所有组件在 early return 后不再调用 hook`, () => {
      const source = fs.readFileSync(path.join(WORLD_DIR, file), 'utf8');
      for (const { name, body } of extractFunctions(source)) {
        // 栈里记录每个未闭合 `{` 块是 if/else 分支还是函数/对象/JSX 表达式：
        // 只有所有外层块均为 if/else（或根级 stack 为空）时的 return 才算组件级 return；
        // 回调函数体内的 `if (...) return;` 不会触发后续顶层 hook 告警。
        const lines = body.split('\n');
        const stack: string[] = [];
        let sawComponentReturn = false;

        for (const line of lines) {
          const trimmed = line.trim();
          if (sawComponentReturn && /(^|[\s=({])use[A-Z]\w*\s*\(/.test(line)) {
            throw new Error(`${file} -> ${name} 在 early return 之后调用了 hook：${trimmed}`);
          }

          const charRe = /\{|\}|return\b/g;
          let m: RegExpExecArray | null;
          while ((m = charRe.exec(line)) !== null) {
            const tok = m[0];
            if (tok === '{') {
              stack.push(/^\s*(else\b|if\s*\()/.test(trimmed) ? 'if' : 'other');
            } else if (tok === '}') {
              stack.pop();
            } else if (stack.every((s) => s === 'if')) {
              sawComponentReturn = true;
            }
          }
        }
      }
    });
  }

  it('Pseudo3DCharacterCard 的 rotateX/rotateY 必须经 deg 字符串插值（防原生按弧度渲染侧躺）', () => {
    const source = fs.readFileSync(path.join(WORLD_DIR, 'Pseudo3DCharacterCard.tsx'), 'utf8');
    expect(source).not.toMatch(/rotateX:\s*Animated\.add/);
    expect(source).not.toMatch(/rotateY:\s*Animated\.add/);
    expect(source).toContain("'-45deg', '45deg'");
  });
});
