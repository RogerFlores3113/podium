import type { Composer } from '../../core/module'
import { slot, useSlot } from '../../core/registry'
import { useDrop } from '../../ui/drop'

/** Offers something pasted or dropped to the modules. True when one of them took it. */
export const takeIn = (data: DataTransfer, composer: Composer): boolean => slot('intake').some(intake => intake.take(data, composer))

/** A place where files can be dropped into the message. */
export function useMessageDrop(composer: Composer) {
  const isTaken = useSlot('intake').length > 0
  return useDrop(isTaken ? data => takeIn(data, composer) : null)
}
