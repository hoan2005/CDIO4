import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import ReactMarkdown from 'react-markdown'
import rehypeKatex from 'rehype-katex'
import remarkMath from 'remark-math'
import ts from 'typescript'

const source = readFileSync(new URL('../src/utils/chatMathMarkdown.ts', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 },
})
const { formatChatMathMarkdown } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`)

function renderMath(content) {
  return renderToStaticMarkup(React.createElement(ReactMarkdown, {
    remarkPlugins: [remarkMath],
    rehypePlugins: [rehypeKatex],
    children: formatChatMathMarkdown(content),
  }))
}

test('renders the tangent derivation as a display equation with all rows', () => {
  const derivation = String.raw`\begin{aligned}y-4 &= 9(x-2) \\ y &= 9x-14\end{aligned}`
  for (const math of [derivation, `$$${derivation}$$`, String.raw`\[${derivation}\]`]) {
    const html = renderMath(`Viết phương trình tiếp tuyến\n\n${math}\n\nĐáp số`)
    assert.match(html, /class="katex-display"/)
    assert.match(html, /9x-14/)
    assert.doesNotMatch(html, /katex-error|undefined/)
  }
})

test('shows a missing-formula message and preserves literal code', () => {
  const html = renderMath('undefined\n\n$$undefined$$\n\n`undefined`')
  assert.equal(html.match(/Công thức ở bước này bị thiếu\./g)?.length, 2)
  assert.match(html, /<code>undefined<\/code>/)
})

test('removes escaped line breaks at formula boundaries before rendering', () => {
  const html = renderMath(String.raw`$$\ny_0=f(2)=4.\n$$` + '\n\n'
    + String.raw`$$\nf'(x)=3x^2-3.\n$$` + '\n\n'
    + String.raw`\[\n\boxed{y=9x-14}\n\]`)
  assert.equal(html.match(/class="katex-display"/g)?.length, 3)
  assert.match(html, /y_0=f\(2\)=4/)
  assert.match(html, /f(?:'|&#x27;|&#39;)\(x\)=3x\^2-3/)
  assert.match(html, /\\boxed\{y=9x-14\}/)
  assert.doesNotMatch(html, /\\n|katex-error/)
})

test('preserves LaTeX commands beginning with n', () => {
  const content = String.raw`$$\nabla f \ne 0\n$$` + '\n\n' + String.raw`$\nu_0$`
  const formatted = formatChatMathMarkdown(content)
  assert.ok(formatted.includes(String.raw`\nabla f \ne 0`))
  assert.ok(formatted.includes(String.raw`$\nu_0$`))
  assert.doesNotMatch(renderMath(content), /katex-error/)
})

test('decodes escaped Markdown paragraphs and doubled TeX commands together', () => {
  const content = String.raw`## Đề bài và hướng giải\n\nCho hàm số $y=x^3-3x+2$.\n\n1. Tính đạo hàm\n\n$$\n\\begin{aligned}\ny' &= \\frac{d}{dx}(x^3-3x+2) \\\\ &= 3x^2-3.\n\\end{aligned}\n$$\n\n2. Tính hệ số góc\n\n$$\nk=3\\cdot 2^2-3=9.\n$$\n\nĐáp số $$\ny-4=9(x-2)\\Longrightarrow y=9x-14.\n$$`
  const html = renderMath(content)
  assert.match(html, /<h2>Đề bài và hướng giải<\/h2>/)
  assert.match(html, /<p>Cho hàm số /)
  assert.equal(html.match(/class="katex-display"/g)?.length, 3)
  assert.match(html, /<mtable/)
  assert.match(html, /<mfrac>/)
  assert.match(html, /⋅/)
  assert.match(html, /⟹/)
  assert.doesNotMatch(html, /\\n|katex-error/)
})

test('preserves escaped newlines written as literal code', () => {
  const content = 'Ký tự `' + String.raw`\n` + '`' + String.raw`\n\nĐoạn tiếp theo.`
  const html = renderMath(content)
  assert.match(html, /<code>\\n<\/code>/)
  assert.match(html, /<p>Đoạn tiếp theo\.<\/p>/)
})
