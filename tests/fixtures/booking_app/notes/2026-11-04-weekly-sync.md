# Weekly sync, November 4, 2026

Present: Marisol Quade (program), Nadia Voss (product), Tobias Wrenfield (tech lead), Ines Okafor-Lind, Devon Achterberg, Hana Pellworth, Callum Drossi

## Discussed

- Two clinics will pilot the booking app: Fernhollow Clinic and Saguaro Dental. Launch is December 23. Both want to start before their January rush.
- The pilot covers booking, rescheduling, reminder emails and staff calendars. Deposits come later, in January.
- Hana found that slots moved by an hour after the clocks changed (#302). Ines thinks we should store every time in UTC.
- Slot calculation lives in four places. Ines will pull it into one module first, so later fixes only happen once (#301).

## Decisions

- Pilot scope is fixed as of today. Anything new goes to the January list.

## Actions

- Marisol: kick off with both clinics (BOOK-1)
- Callum: staging environment by November 13 (BOOK-4)
- Ines: UTC change for #302
