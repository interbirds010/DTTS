import { describe, expect, it } from 'vitest'

import { isSingleBlockPasteShortcut, nonEmptyPastedLines } from '../app/utils/paste'

describe('paste helpers', () => {
  it('normalizes multiline clipboard text for block creation', () => {
    expect(nonEmptyPastedLines(' 첫 줄\r\n\r\n둘째 줄 \n 셋째 줄')).toEqual([
      '첫 줄',
      '둘째 줄',
      '셋째 줄',
    ])
  })

  it('recognizes the single-block paste shortcut', () => {
    expect(isSingleBlockPasteShortcut({ key: 'v', ctrlKey: true, shiftKey: true, metaKey: false })).toBe(true)
    expect(isSingleBlockPasteShortcut({ key: 'V', ctrlKey: false, shiftKey: true, metaKey: true })).toBe(true)
    expect(isSingleBlockPasteShortcut({ key: 'v', ctrlKey: true, shiftKey: false, metaKey: false })).toBe(false)
  })
})
