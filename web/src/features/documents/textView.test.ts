import { describe, expect, it } from 'vitest'
import { indentJson, isTextFile, parseDelimited, sizeWords, tidyXml } from './textView'

describe('reading a stored file as text', () => {
  it('knows which files are text', () => {
    expect(['a.JSON', 'b.csv', 'c.xml', 'd.txt', 'e.tsv'].every(isTextFile)).toBe(true)
    expect(['a.pdf', 'b.xlsx', 'c.jpg', undefined].some(isTextFile)).toBe(false)
  })

  it('indents JSON without touching a long number or a string', () => {
    const out = indentJson('{"acct":12345678901234567890,"s":"a, {b}: \\"c\\"","e":{},"l":[1,2]}')
    expect(out).toContain('"acct": 12345678901234567890')
    expect(out).toContain('"s": "a, {b}: \\"c\\""')
    expect(out).toContain('"e": {}')
    expect(out.split('\n')).toEqual(['{', '  "acct": 12345678901234567890,', '  "s": "a, {b}: \\"c\\"",', '  "e": {},', '  "l": [', '    1,', '    2', '  ]', '}'])
  })

  it('leaves text that is not JSON as it was', () => {
    expect(indentJson('{"a": "unfinished')).toBe('{"a": "unfinished')
  })

  it('splits CSV with quotes, doubled quotes, CRLF and a tab-separated file', () => {
    expect(parseDelimited('GSTIN,Name\r\n27A,"Acme, ""Ltd"""\r\n').rows).toEqual([
      ['GSTIN', 'Name'],
      ['27A', 'Acme, "Ltd"'],
    ])
    expect(parseDelimited('a\tb\n1\t2').rows).toEqual([
      ['a', 'b'],
      ['1', '2'],
    ])
    const many = parseDelimited(Array.from({ length: 10 }, (_, i) => `${i}`).join('\n'), 3)
    expect(many.rows).toHaveLength(3)
    expect(many.more).toBe(true)
  })

  it('breaks one-line XML into elements and leaves laid-out XML alone', () => {
    expect(tidyXml('<A><B>1</B><C/></A>')).toBe('<A>\n  <B>1</B>\n  <C/>\n</A>')
    const laid = '<A>\n  <B>1</B>\n</A>'
    expect(tidyXml(laid)).toBe(laid)
  })

  it('words a size', () => {
    expect([sizeWords(900), sizeWords(2048), sizeWords(5 * 1024 * 1024)]).toEqual(['900 bytes', '2.0 KB', '5.0 MB'])
  })
})
