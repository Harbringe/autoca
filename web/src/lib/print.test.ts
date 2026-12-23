import { readFileSync } from 'node:fs'
import { join } from 'node:path'

const css = readFileSync(join(process.cwd(), 'src/styles.css'), 'utf8')

describe('printing', () => {
  it('hides the rest of the page only where there is a sheet, so a report is not blank paper', () => {
    expect(css).toMatch(/body:has\(\.print-sheet\) \* \{\s*visibility: hidden/)
    expect(css).not.toMatch(/^\s*body \* \{/m)
  })
  it('keeps the dark theme off paper', () => {
    expect(css).toMatch(/@media screen \{\s*\.dark \{/)
  })
})
