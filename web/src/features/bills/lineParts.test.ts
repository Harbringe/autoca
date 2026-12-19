import { describe, expect, it } from 'vitest'
import { blankLine, editedLine, type ReadItem } from './billLines'

const line = (over: Partial<ReadItem>): ReadItem => ({ ...blankLine(), ...over })

describe('a line with its size, packing and counts told apart', () => {
  it('keeps boxes and pieces with the count, the unit and the pieces to a box', () => {
    const sold = line({ quantity: '25', unit: 'box', per_box: '12', boxes: '25', pieces: '300' })
    expect(editedLine(sold, { quantity: '20' }, false)).toMatchObject({ boxes: '20', pieces: '240' })
    expect(editedLine(sold, { per_box: '10' }, false)).toMatchObject({ boxes: '25', pieces: '250' })
    const bought = line({ quantity: '1500', unit: 'nos', per_box: '12', boxes: '125', pieces: '1500' })
    expect(editedLine(bought, { quantity: '1200' }, false)).toMatchObject({ boxes: '100', pieces: '1200' })
  })

  it('drops the short name when the wording is changed', () => {
    expect(editedLine(line({ description: 'Namuna Oil 1 Ltr', product: 'Namuna Oil' }), { description: 'Namuna Ghee 1 Ltr' }, false).product).toBe('')
  })
})
