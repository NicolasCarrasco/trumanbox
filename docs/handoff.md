# Answering an agent from your phone

Sometimes an agent needs something only you have: a yes before it sends something, the code your bank just
texted you, or your hands on a sign-in screen. Instead of a long viewer link and "tell me when you're done",
the agent can ask for exactly that, and you answer from your phone in a few seconds.

## How it works

1. The agent calls `box_view` with `ask`:
   - `approve` and a `question` ("Send the invoice to the client?");
   - `code` and what code it is ("SMS code from the bank"), after clicking the field the code goes into;
   - `takeover` and what to do ("Sign in with your account; it asks for a captcha").
2. It puts a short link, `/h/<id>`, in its reply to you, wherever you are talking to it. The link is behind the
   panel's login.
3. The page shows what the agent asks, which box and site, and a live picture of the box's screen. Then:
   - **approve**: two large buttons, **Approve** and **Deny**, and an optional note for the agent;
   - **code**: one field that your phone fills from the SMS when it can (`one-time-code`). TrumanBox types it
     into the box's focused field and, if you leave the box ticked, presses Enter;
   - **takeover**: the link skips the page and opens the box's screen, with the request on top. Do the step
     there and tap **Done, back to the agent**; you stay on the screen.
4. The agent reads your answer with `box_handoff_status {id, wait}`: the call waits up to two minutes for you,
   so the agent goes on as soon as you answer. `pending`, `approved`, `denied`, `done` or `expired` (nobody
   answered in 30 minutes), plus your note. If you do the step and forget to tap Done, the agent notices that
   the page moved on and looks for itself. While the request is open, the agent's window stays open and the
   box stays awake, however long the agent has been waiting.
5. A step that comes in parts (a check, then a password) keeps **one link**: the agent reopens the same request
   with the next part (`box_view {handoff_id}`) and the screen or page you have open shows it, with a short
   vibration.

## What the agent never sees

A code you type on the page goes straight into the box. It is not stored anywhere, the agent's tool answers
never include it, and for 10 minutes any result that would show it says `[code]` instead. Screenshots are
pixels and are not scrubbed, the same as with [box secrets](secrets.md).

Only you, signed in to the panel, can answer a request. An agent token gets `401` on those routes, so an agent
cannot approve its own question.

## On the screen, with a finger

The viewer works with touch ([On a phone](remote-access.md#on-a-phone)). Three controls in its bottom bar
help with the fiddly steps:

| Control | What it does |
| --- | --- |
| **Select** (instead of Scroll) | One finger drags like a held mouse button. Holding a finger for half a second and then moving it also drags: press, hold, move, release. Movement reaches the box in small steps, so sliders and drag-and-drop lists follow your finger |
| **Lock** | Two fingers stop zooming and panning, so a second finger near a slider is not taken for a pinch |
| **2×** | Zooms to twice the fitted size around the last spot you touched; tap again to fit |

TrumanBox does not solve captchas or verification steps. It puts them in front of you, comfortably.

## While the panel is open

A new request makes the tab's title blink and the phone vibrate. Open requests also show on the box's card.
