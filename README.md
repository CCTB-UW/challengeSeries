# challengeSeries

Detects challenge series from the existing challenge **requirements** (prerequisites).
You don't need to set anything per challenge.

For every challenge in a series the plugin

- adds an info text directly below the challenge description, e.g.
  _"Dies ist die zweite Challenge einer Serie von vier Challenges mit insgesamt 47 Punkten.
  Sobald diese Challenge gelöst wurde, wird die nächste Challenge der Serie freigeschaltet."_
- shows an icon with the position (`2/4`) in the upper right corner of the challenge button on
  the board. It shows a lock icon while the challenge is still locked, and locked challenges
  can't be opened.

## Settings

`Admin → Plugins → Challenge Series` (`/admin/challengeseries`):

| Toggle           | Effect                                                                                                                                                                     |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Challenge Series | Turns series building on or off for the whole site. When it's off, there is no info text, no series data and no icons.                                                     |
| Series Icons     | Turns the board icons on or off. When it's on, locked series challenges set to "Hidden" behaviour are still shown on the board, with a lock icon, instead of being hidden. |

Both are on by default.

## How series are selected

Every challenge picks **one predecessor** from its prerequisites, and these links form the series.
A challenge without prerequisites can start a series, but it isn't a series on its own.
A series must contain at least two challenges.

A challenge may require more than its direct predecessor: often the whole series so far plus
other challenges that were solved earlier (`x`, `y`):

```
A: []
B: [A, x, y]
C: [A, B, x, y]
D: [A, B, C, x, y]
```

The predecessor is the prerequisite that is **deepest in the prerequisite graph**, meaning the one
with the longest requirement chain behind it. Everything else a challenge requires lies before
that prerequisite, so C picks B and D picks C. `x` and `y` are never picked here, so they don't
become part of the series.

Result: `A → B → C → D` (series of four, points = sum of all four values).

## Tie-breakers

There's only a tie if several prerequisites have the same depth. In the example this happens
for B: `A`, `x` and `y` all have no prerequisites themselves. The rules below are applied in order:

1. **Same category** as the challenge wins.
2. **Fewest dependents** wins: the prerequisite that the fewest challenges require. Generic
   "solve this first" challenges that many challenges require lose to the actual series start.
3. **Most recently created** wins (highest id).

If all three are equal, the structure alone can't say which one starts the series. To make it
clear, put the series in its own category.

## Other details

- If a challenge is the predecessor of several challenges (a branch), the next challenge is the
  one with the lowest `position`, then the lowest id. The other branches still show their own
  chain.
- Cycles in the requirements are ignored safely.
- Whether a challenge is locked follows core: all of its prerequisites must be solved.
