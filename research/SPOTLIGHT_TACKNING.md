# Råtäckning för fyra Spotlight-aktier

Körning 48229487093 den 9 december 2026. Fyra avgränsade sökningar med prislistans råval bekräftat i det renderade formuläret. Urvalet omfattar två aktiva och två avnoterade instrument. Omsättningens median beskriver de observerade raderna i respektive fönster. Datum är lokala handelsdatum. Sessionsantalen har separat kontrollerats mot XSTO-kalendern.

| Kortnamn och ISIN | Från och med – till och med | Giltiga / väntade sessioner | Längsta obrutna följd | Medianomsättning i kr |
|---|---|---:|---:|---:|
| APRTEC SE0027099060 | 2026-11-02 – 2026-12-08 | 27/27 | 27 | 142 560,90 |
| SVEA SE0030252599 | 2026-11-02 – 2026-12-08 | 27/27 | 27 | 4 382 308,30 |
| MODI SE0005798923 | 2025-09-15 – 2025-10-03 | 14/15 | 10 | 16 478,25 |
| POLAR SE0023467162 | 2026-09-28 – 2026-10-19 | 16/16 | 16 | 7 200,60 |

84 av 85 instrumentdagar gav sex ifyllda numeriska fält: antal avslut, stängning, högsta, lägsta, aktievolym och omsättning. MODI 2025-09-19 gav ingen giltig rad enligt testet. Orsaken är oavgjord. Båda avnoterade aktierna hade en rad på sista handelsdagen. Alla 85 instrumentdagar saknar belagd officiell öppningskurs i detta underlag. Samtliga 84 dagsrader saknar separata fält för bolagshändelser, villkor, betalningsdag och slutavräkning. Avnoteringens likvid får inte härledas från sista avslutet. Dagsraderna innehåller kortnamn; identiteten bygger på börsens instrumentkort och daterade meddelanden.

[Körlogg](https://github.com/tartkennet/MomentumCloud/actions/runs/48229487093/job/148049395981), [APRTEC:s instrumentkort](https://spotlightstockmarket.se/en/companies/irtrade/?InstrumentId=XSAT0000452636), [SVEA:s instrumentkort](https://www.spotlightstockmarket.com/en/companies/irtrade?InstrumentId=XSAT0000546141), [MODI:s avnotering](https://news.cision.com/se/spotlight-stock-market/r/market-notice-182-25---motion-display-scandinavia-ab-will-be-delisted-after-close-of-the-market-on-o%2Cc4243373), [POLAR:s instrumentkort med historiklänk](https://spotlightstockmarket.se/en/companies/irtrade?InstrumentId=XSAT0000303561).

## Stockholmsbörsen, First North och regulatoriska filer

Nasdaqs beskrivning av Download CSV under ett instruments Trades avser aktuell handelsdag med 15 minuters fördröjning. För minutarkiven anger den allmänna informationssidan 24 timmar, medan den särskilda rapportkatalogen anger 48 timmar. Spotlight-sidan länkade vid direktkörningen vidare till Nasdaqs särskilda Spotlight-katalog. Ingen nedladdningsbar datarad och därmed inga bekräftade auktions-, makulerings- eller rättelseflaggor erhölls vid provet. Historiska öppningspriser för Nasdaq Stockholm eller First North är fortfarande obelagda i denna kontroll.

[Nasdaqs beskrivning av CSV per instrument](https://www.nasdaq.com/market-regulation/nordic/mifid-ii), [Spotlights aktuella Nasdaq-katalog](https://tradereports.nasdaq.com/spotlight/trade-reports/post-trade), [Nasdaq Nordic](https://tradereports.nasdaq.com/shares/trade-reports/post-trade), [observerad hänvisning](https://github.com/tartkennet/MomentumCloud/actions/runs/48229606960/job/148049806782).

Reproducera med Python och Chrome på PATH via python research/spotlight_strata.py. Enbart gränssnitten prövas med --interfaces-only. Skriptet använder offentliga läsningar och ingen portfölj eller nyckel. Inga källrader används för rangordning eller exekvering. Stickprovet avser XSAT och ger ingen certifierad A/B/C-session eller femårsavkastning.
