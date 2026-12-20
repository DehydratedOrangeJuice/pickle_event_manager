A visually appealing tournament bracket overview for the event 
Should be able to handle multiple common formats for pickleball events like single elimination, double elimination, round robin, double round robin. 

Build order (decided 2026-12-19): single elimination, then double elimination, then round robin, then double round robin. Brackets come after registration and admin are done.

This should be within the tournament entity since each tournament/event would have their own brackets.

Not all events would use bracketing, as such the option to omit this is good; since we would be using the app just to handle registration in some cases.

League play (teams of 6 to 10 players, schedules, standings) is a stretch goal, after brackets.

Built 2026-12-19: single and double elimination. Each division can have its own bracket (optional). The organizer draws it from the confirmed teams with seed numbers or a random draw, then taps the winner of each match and can add the score. Double elimination has a reset final if the losers-bracket team wins the grand final. Players see the bracket from the event page.

Built 2026-12-20: round robin and double round robin (3 to 16 teams; every team plays every other team once, or twice). A standings table ranks the teams by wins, then head-to-head wins among the tied teams, then point difference, then points scored, then seed. Every format now records points per game for each side (up to 3 games); the games won decide the winner, so the organizer can type the score instead of tapping the winner.
