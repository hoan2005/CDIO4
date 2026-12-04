const markdownMath = new RegExp([
  /(`{3,}[\s\S]*?`{3,}|``[^`\n]*``|`[^`\n]*`)/,
  /\$\$([\s\S]*?)\$\$/,
  /\\\[([\s\S]*?)\\\]/,
  /\\\(([^\n]+?)\\\)/,
  /(?<!\$)\$([^$\n]+)\$(?!\$)/,
  /((?:\\begin\{aligned\}|^[ \t]*[A-Za-z][^\n$&]*&=)[\s\S]*?\\end\{aligned\})(?:[ \t]*\$\$)?/,
  /^[ \t]*undefined[ \t]*$/,
].map(pattern => pattern.source).join('|'), 'gm')
const missingFormula = '*Công thức ở bước này bị thiếu.*'
const escapedMathCommand = /(?<!\\)\\\\(?=(?:begin|end|[dt]?frac|[dt]?binom|cdot|times|(?:Long|long)?(?:Right|right)arrow|Leftrightarrow|left|right|big[lmr]?|Big[lmr]?|boxed|sqrt|text|ldots|dots|quad|qquad|leq?|geq?|neq|nabla|sin|cos|tan|log|ln|lim|sum|int)(?![A-Za-z]))/g

function trimMathBody(body: string): string {
  const commands = body.replace(escapedMathCommand, '\\')
  // Chỉ sửa dấu ngắt hàng bị escape hai lần khi khối cũng có lệnh bị escape hai lần.
  const math = commands === body ? body : commands.replace(/(?<!\\)\\{4}(?!\\)/g, '\\\\')
  // \n là xuống dòng bị escape. Giữ lệnh thật như \neq, \nabla, \ne, \ni và \nu.
  return math.replace(/(?<!\\)\\n(?![A-Za-z]{2}|[eiu])/g, '\n').trim()
}

function displayMath(body: string): string {
  return `\n\n$$\n${body.trim().replace(/⇔/g, '\\Leftrightarrow ')}\n$$\n\n`
}

export function formatChatMathMarkdown(content: string, isAssistant = true): string {
  // Gỡ backtick khi cả đoạn code chỉ chứa một công thức đã có dấu phân cách.
  const unwrapped = content.replace(
    /(```|``|`)[ \t\n]*(\$\$[^$]+\$\$|\$[^$\n]+\$|\\\[[\s\S]+?\\\]|\\\([^\n]+?\\\))[ \t\n]*\1/g,
    '$2',
  )

  const chunks: string[] = []
  let cursor = 0
  for (const match of unwrapped.matchAll(markdownMath)) {
    const [token, code, display, bracket, paren, inline, aligned] = match
    const index = match.index ?? cursor
    chunks.push(formatProse(unwrapped.slice(cursor, index), isAssistant))
    cursor = index + token.length
    if (code !== undefined) {
      chunks.push(code)
      continue
    }
    const block = display ?? bracket ?? aligned
    if (block !== undefined) {
      const body = trimMathBody(block)
      const math = aligned && !body.startsWith('\\begin{aligned}') ? `\\begin{aligned}\n${body}` : body
      chunks.push(isAssistant && body === 'undefined' ? `\n\n${missingFormula}\n\n` : displayMath(math))
      continue
    }
    const inlineMath = paren ?? inline
    if (inlineMath === undefined) {
      chunks.push(isAssistant ? missingFormula : token)
      continue
    }
    const body = trimMathBody(inlineMath)
    chunks.push(isAssistant && body === 'undefined' ? missingFormula : formatInlineMath(body))
  }
  chunks.push(formatProse(unwrapped.slice(cursor), isAssistant))
  return chunks.join('')
}

function formatProse(text: string, isAssistant: boolean): string {
  return isAssistant ? text.replace(/(?<!\\)\\(?:r\\n|n)/g, '\n') : text
}

function formatInlineMath(body: string): string {
  if (!body.includes('⇔')) return `$${body.replace(/\n/g, ' ')}$`
  const steps = body.split('⇔').map(step => step.trim()).filter(Boolean)
  const rows = steps.map((step, index) => index === 0 ? `&${step}` : `&\\Leftrightarrow\quad ${step}`)
  return displayMath(`\\begin{aligned}\n${rows.join(' \\\\\n')}\n\\end{aligned}`)
}
