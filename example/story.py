"""The prompts of someone who doesn't exist, and what machines wrote around them.

Each chat: tool, computer, project, title, model, when it began, and its messages as (minutes later, who, words, more).
`who` is `me` for the person. The others are the kinds of "user" message that tools write into the same files.
"""

CHATS = [
 ("gemini-cli", "laptop", "tide-table", None, "example-fast-1", "2026-02-07T10:12", [
  (0, "me", "is there a free source for tide predictions I could read from a small program?"),
  (6, "me", "just the station nearest the harbour, high and low water for the next 7 days"),
  (15, "me", "ok write it in python, no libraries if possible"),
  (31, "me", "it prints times in UTC. I want local time, and it has to survive the clocks changing"),
 ]),
 ("cursor", "laptop", "tide-table", "Tide page", "example-fast-1", "2026-02-14T09:40", [
  (0, "me", "make a web page that shows today's tides big enough to read from across the boathouse"),
  (9, "me", "the numbers are fine but nobody knows what 4.1 m means for us. say whether the slipway is usable"),
  (22, "me", "slipway works from 1.2 m upwards. below that it should say wait, and until when"),
  (23, "button", "Implement the plan as specified, it is attached for your reference. Do NOT edit the plan file itself."),
  (48, "me", "love it. now the same for tomorrow, smaller, underneath"),
 ]),
 ("cursor", "laptop", "tide-table", "Slipway warning", "example-fast-1", "2026-02-21T17:05", [
  (0, "me", "someone launched at 1.3 m with wind from the west and scraped the hull. add a wind check: over 20 knots west means wait, whatever the tide"),
  (14, "me", "why does it say wait when there is no wind data at all? no data should say so, not guess"),
  (30, "me", "good. write the rule on the page in one sentence so people can argue with it"),
 ]),
 ("hermes", "desktop", "allotment", "What to sow in March", "example-fast-1", "2026-03-01T08:20", [
  (0, "me", "clay soil, north-facing slope, last frost usually around 20 April. what can go in the ground in March without a greenhouse?"),
  (4, "me", "skip the kale, nobody here eats it"),
  (9, "me", "put that in a table by week, and leave a column for what actually happened"),
  (10, "notification", "[IMPORTANT: Background process finished: table saved]"),
 ]),
 ("opencode", "desktop", "allotment", "Planting diary", "example-fast-1", "2026-03-08T11:02", [
  (0, "me", "turn planting.csv into a page I can fill in on my phone with muddy fingers. big buttons"),
  (1, "subagent", "Look through the folder and report every file that mentions planting.csv."),
  (17, "me", "it forgets everything when I lose signal behind the shed. keep it on the phone and send it later"),
  (44, "me", "works! one more: a photo per bed, but shrink it first, the connection is awful there"),
 ]),
 ("claude-code", "laptop", "tide-table", "Text the crew before a launch", "example-large-1", "2026-03-15T18:30", [
  (0, "me", "every Friday at 18:00 I'd like the weekend's launch windows to go out to the crew by email. what's the simplest way that I don't have to babysit?"),
  (7, "me", "option 2. but I want to see the first one before anyone else does"),
  (8, "subagent", "Find every place in this repository that sends or formats a date. Report the file and line of each. Don't change anything."),
  (12, "notification", "<task-notification>\nBackground command finished: all 14 tests passed\n</task-notification>"),
  (19, "me", "subject line should be the best window itself, like \"Sat 10:40 to 13:15\". most people won't open it"),
  (26, "me", "send it to me now as a test", {"queued": True}),
  (33, "me", "arrived. Sunday is missing though?"),
 ]),
 ("claude-code", "laptop", "tide-table", "Text the crew before a launch", "example-large-1", "2026-03-20T18:00", [
  (0, "scheduled", "<scheduled-task name=\"weekend-windows\">Send this weekend's launch windows to the crew list.</scheduled-task>"),
 ]),
 ("claude-code", "laptop", "tide-table", "Text the crew before a launch", "example-large-1", "2026-03-27T18:00", [
  (0, "scheduled", "<scheduled-task name=\"weekend-windows\">Send this weekend's launch windows to the crew list.</scheduled-task>"),
  (95, "me", "two people wrote back asking to be taken off. add a line at the bottom that does that without me"),
 ]),
 ("antigravity", "laptop", "club-newsletter", "April issue", "example-fast-1", "2026-04-03T20:10", [
  (0, "me", "here are 11 emails from members. pull out what belongs in the newsletter and leave out the complaints about the bins"),
  (12, "me", "you made the regatta sound like a triumph. we came second to last. keep it cheerful but true"),
  (25, "me", "shorter. it has to fit on one page when it's printed and pinned to the door"),
 ]),
 ("codex", "desktop", "squeezebox", "Accordion tuner", "example-fast-1", "2026-04-11T13:45", [
  (0, "me", "I'm learning the accordion and I can't hear when I'm on the wrong bass button. can a page listen to the microphone and show me the note?"),
  (18, "me", "it jumps between two notes when I hold a chord. show the lowest one only"),
  (19, "other-session", "The tuner branch is ready. Please review the change to pitch.js and reply with what you find.", {"trigger": "app_tool_send_message"}),
  (37, "me", "now make it a game: show a button, wait until I press it, then the next"),
  (58, "me", "slower. I am not a teenager"),
 ]),
 ("hermes", "desktop", "allotment", "Slugs", "example-fast-1", "2026-04-26T07:15", [
  (0, "me", "something ate all the lettuce overnight, no slime trails. what else could it be?"),
  (3, "me", "holes are clean and round, stems cut at the base", {"image": "lettuce.jpg"}),
  (8, "me", "cutworms it is. what do I do tonight that doesn't involve poison?"),
 ]),
 ("claude-code", "desktop", "squeezebox", "Practice log", "example-large-1", "2026-05-09T10:00", [
  (0, "me", "read the last month of practice sessions and tell me honestly whether I'm getting better"),
  (5, "me", "that's flattering but the mistakes per minute went up. look again"),
  (11, "me", "BACKGROUND\nSession 1: 14 wrong of 120\nSession 9: 11 wrong of 180\nSession 17: 16 wrong of 410\nFOREGROUND\nso per button pressed I did improve? show me that line instead of the other one"),
  (13, "notification", "This session is being continued from a previous conversation that ran out of context. The person is plotting practice results."),
  (24, "me", "yes. that's the one. put it on the first page"),
 ]),
 ("cursor", "laptop", "club-newsletter", "Print layout", "example-fast-1", "2026-05-16T19:20", [
  (0, "me", "the PDF has a second page with one line on it. every single time. find out why before you change anything"),
  (21, "me", "ok so it's the footer. drop the footer"),
 ]),
 ("claude-code", "laptop", "house-move", "What goes where", "example-large-1", "2026-06-06T08:50", [
  (0, "me", "we move on 11 July. here's a list of 60 things to do, in no order. sort it by what goes wrong if it's late"),
  (9, "me", "the piano isn't optional, it's an accordion and it comes with me in the car"),
  (16, "me", "make me a page with only today's three things. I panic when I see all 60"),
  (17, "subagent", "Check whether any date in moving.md falls on a public holiday. Reply with a list."),
  (40, "me", "can it also tell me what I can safely forget about until July?"),
 ]),
 ("claude-code", "desktop", "house-move", "What goes where", "example-large-1", "2026-06-20T21:14", [
  (0, "me", "new flat is 3.40 by 4.15 with a door in the short wall. does the big table fit, with chairs pulled out?"),
  (6, "me", "draw it. I don't trust numbers at this hour"),
  (20, "me", "and if the bookshelf goes behind the door?"),
 ]),
 ("codex", "laptop", "house-move", "Box labels", "example-fast-2", "2026-07-04T15:30", [
  (0, "me", "print labels for 38 boxes: room, what's inside, and a number. sticker sheet is 3 by 8"),
  (9, "me", "rooms by colour please, the movers won't read"),
  (10, "other-session", "Label sheet generated. Confirm the colours before I archive this thread.", {"trigger": "app_tool_send_message"}),
 ]),
 ("hermes", "desktop", "house-move", "Router", "example-fast-2", "2026-07-13T22:40", [
  (0, "me", "internet at the new place drops every evening at about nine. where do I start?"),
  (7, "me", "it's the baby monitor next door, isn't it"),
  (12, "me", "changed the channel, two evenings fine now. write down what I did so I can find it again"),
 ]),
 ("opencode", "desktop", "tide-table", "Moved further north", "example-fast-2", "2026-08-01T09:05", [
  (0, "me", "new harbour, new station. where in the code do I change it, and what else assumes the old one?"),
  (1, "subagent", "List every constant in this folder that looks like a station number, a height or a compass direction."),
  (13, "me", "the slipway here points east. so the wind rule is the wrong way round now"),
  (29, "me", "make harbour a setting then. station, slipway height, bad wind. one file per harbour"),
 ]),
 ("claude-code", "laptop", "tide-table", "Other harbours", "example-large-2", "2026-08-15T10:22", [
  (0, "me", "three clubs along the coast want this. what has to change so they can set up their own harbour without me?"),
  (8, "me", "no accounts. a link per harbour is enough, nothing here is secret"),
  (9, "other-session", "<cross-session-message from=\"harbour-forms\">The form is done. It writes one file per harbour.</cross-session-message>"),
  (31, "me", "what stops a joker from setting the slipway height to zero?"),
  (45, "me", "right, so changes wait for me unless it's their own harbour. do that"),
  (46, "notification", "<task-notification>\nBackground command finished: 31 tests passed, 1 skipped\n</task-notification>"),
  (52, "me", "which one is skipped and why?"),
 ]),
 ("antigravity", "laptop", "club-newsletter", "September issue", "example-fast-2", "2026-09-05T18:45", [
  (0, "me", "I'm in the new club now and they have a newsletter too, and it's worse. here's the last one. what would you fix first?"),
  (11, "me", "be kind, the person who makes it is 80 and does it all by hand"),
  (19, "me", "write them a note offering help, without sounding like I think they need any"),
 ]),
 ("claude-code", "desktop", "squeezebox", "First tune by heart", "example-large-2", "2026-09-19T16:10", [
  (0, "me", "record me playing and mark every bar where I slow down"),
  (14, "me", "it marks the bars where the tune itself slows down. compare with the written tempo, not with the bar before"),
  (36, "me", "bars 17 to 20, every time. make a loop of just those at 70 percent speed"),
 ]),
 ("cursor", "laptop", "allotment", "Compost calculator", "example-fast-2", "2026-10-03T12:00", [
  (0, "me", "balcony only now. how many tomato plants can live in four 40 litre pots without hating each other?"),
  (10, "me", "make the old planting page work for pots. a bed is now a pot, everything else stays"),
 ]),
 ("gemini-cli", "laptop", "tide-table", None, "example-fast-2", "2026-10-17T07:55", [
  (0, "me", "the tide service changed its address and everyone sees yesterday's tides. quickest fix?"),
  (4, "me", "and make the page say loudly when its numbers are older than a day. wrong tides are worse than no tides"),
 ]),
 ("claude-code", "laptop", "tide-table", "Never show old tides", "example-large-2", "2026-10-17T08:10", [
  (0, "me", "look at what I just did in the terminal, tidy it up and write a test that would have caught this"),
  (6, "me", "the test should pretend it is tomorrow, not wait for it"),
  (15, "subagent", "Run the whole test suite and report only failures, with the file and line of each."),
  (18, "notification", "<task-notification>\nBackground command finished: 34 tests passed\n</task-notification>"),
  (21, "me", "ship it, then tell the three clubs in two sentences what happened"),
 ]),
 ("claude-code", "laptop", "club-newsletter", "Winter issue", "example-large-2", "2026-11-07T19:30", [
  (0, "me", "I'm making the newsletter now, apparently. set it up so that anyone in the club can send a story by email and I only choose"),
  (12, "me", "never publish a phone number, even if they put one in"),
  (25, "me", "one page. it fits on the door or it doesn't go in"),
 ]),
 ("codex", "desktop", "squeezebox", "Two people at once", "example-fast-2", "2026-11-21T14:20", [
  (0, "me", "a neighbour plays the fiddle. can the tuner tell us apart if we play together?"),
  (16, "me", "then don't. just show when we drift apart in tempo, and who sped up"),
  (41, "me", "it was me. it is always me"),
 ]),
 ("claude-code", "laptop", "tide-table", "A year of tides", "example-large-2", "2026-12-12T09:15", [
  (0, "me", "how many times did someone look at the page this year, and how often did it say wait?"),
  (6, "me", "nobody scraped a hull since February. can you see that in the data or is that just me being proud?"),
  (14, "me", "fair. write it up as a story for the newsletter, one page, and say what we don't know"),
 ]),
]
