import type { Offer } from '../../api/schema'
import { Button } from '../../ui/button'
import { Dialog } from '../../ui/dialog'
import { Row, Rows } from '../../ui/page'
import { apply, hasPlace, isOpen, nameOf, replaces, textOf, type Here } from './offers'

/** What came along and would change how models answer. The person decides on each. */
export function Review({ offers, here, onClose }: { offers: Offer[]; here: Here; onClose(): void }) {
  return (
    <Dialog
      title="Settings in this file"
      onClose={onClose}
      wide
      actions={
        <Button kind="primary" onClick={onClose}>
          Done
        </Button>
      }
    >
      <p>These change what models are told or how Podium works, so nothing is used before you say so.</p>
      <Rows label="Settings in this file">
        {offers.filter(offer => hasPlace(offer, here)).map((offer, index) => {
          const open = isOpen(offer, here)
          return (
            <Row
              key={index}
              item
              title={nameOf(offer)}
              note={
                <>
                  <span className="plain-words">{textOf(offer)}</span>
                  {open && replaces(offer, here) && (
                    <>
                      <br />
                      <em>Takes the place of what you have there now.</em>
                    </>
                  )}
                </>
              }
            >
              {open ? (
                <Button small aria-label={`Use: ${nameOf(offer)}`} onClick={() => void apply(offer)}>
                  Use
                </Button>
              ) : (
                <span className="muted small">In use</span>
              )}
            </Row>
          )
        })}
      </Rows>
    </Dialog>
  )
}
