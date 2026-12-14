"""The book's own exercises: the ones no card can produce.

*4000 Essential English Words*, Book 1 prints a different kind of practice in
almost every unit. They all come down to three shapes, and these are them, read
off the page and checked by hand.

CHOOSE  (unit, stem, [options], index of the right one)
        The stem can be empty: then the options are whole sentences and the
        question is which one makes sense.
PICK2   (unit, [four words], (first, second)) — the two that belong together
PUZZLE  (unit, sentence with the clue in **stars**, answer)

The question a PICK2 asks is not the same in both units, so it is named here.
"""

PICK2_ASKS = {1: "Which two are opposites?", 28: "Which two belong together?"}

CHOOSE = []

PICK2 = []

PUZZLE = []
