# Teknisk ROIC-pilot Sverige

Sandvik valdes som första test av datakedjan eftersom bolaget har verifierade primärkällor och en enda stamaktie. Tre oberoende Q3-fönster 2024–2026. Detta är **inte** ett återskapande av ett historiskt börsurval. Det finns ingen rangordning eller sektorvikt med bara en kandidat. Att det saknas avnoterade bolag är tillåtet i piloten, inte för en slutsats om hela börsen.

## Reproducera

Ladda ner MAX-CSV under Historical Prices Chart på [Nasdaq: SAND](https://www.nasdaq.com/european-market-activity/shares/sand?id=TX316). Kör `python research/roic-se-pilot/replay.py /sökväg/SAND-MAX.csv`. Råa kursserier ingår inte. Endast beräknade resultat och bokslutsfält finns här; inga kontouppgifter, ordrar eller data från användarens portfölj.

Bokslut (MSEK): koncernuppgifter från Sandviks första publicerade årsredovisning för respektive år, med historiska jämförelsetal från samma rapport. I 2023 års rapport gäller omsättning och EBIT kvarvarande verksamhet även för jämförelseåret; 2022 års balans är koncernbalans. Här används totalt eget kapital, lån och leasing i räntebärande skulder, inga pensionsavsättningar, och capex för materiella och immateriella anläggningar i investeringsflödet. Den fasta 0,79-faktorn är en modellregel, inte ett påstående om svensk bolagsskatt. Antalet utgivna aktier används som approximation för börsvärdet. Omsättningsproxy: volym gånger stängningskurs.

- [Årsredovisning 2023](https://www.annualreport.sandvik/en/2023/) · [publicerad 13 mars 2024](https://view.news.eu.nasdaq.com/view?id=b80268a5cf5bedd89b85ba8ba29f0cf14&lang=en)
- [Årsredovisning 2024](https://www.annualreport.sandvik/en/2024/) · [publicerad 10 mars 2025](https://www.home.sandvik/en/news-and-media/news/2025/03/sandvik-ab-annual-report-2024/)
- [Årsredovisning 2025](https://www.annualreport.sandvik/en/2025/) · [publicerad 10 mars 2026](https://www.home.sandvik/en/news-and-media/news/2026/03/sandvik-ab-annual-report-2025/)

Lokala minimigränser i piloten: 10 mdkr i börsvärde, 50 kr kurs, 50 mkr i genomsnittlig dagsomsättning under 20 dagar. Avsiktligt valt som avrundade svenska pilotgränser i stället för att tillämpa amerikanska dollar direkt. Trösklarna hölls lika i de tre fönstren. Start 25 000 kr simulerat, upp till 2 500 kr i aktien, hela aktier och resten ligger i kassa utan ränta. Köp tidigast nästa handelsdags stängning, för samma tidsstämplar som index; avviker från USA-testets öppningskurs. Stängningen i slutet av september är en simulerad försäljning, så båda sidors kostnader ingår (0,25 %, minst 1 kr, plus 0,05 % antaget prisavdrag/påslag). Inga kontoskatter. För den enda aktiva innehavsperioden inföll ordinarie utdelning före köpet. [Jämförelseindex OMX Stockholm Gross Index](https://fred.stlouisfed.org/data/NASDAQOMXSGI) är bred svensk totalavkastning i SEK och har inga avgifter i jämförelsen.

## Krav för nästa steg

1. Börja med ett samtida, daterat storbolagsurval för varje körning. Nasdaq publicerar historiska månadsfiler och liständringar. Använd orderbok/ISIN för att knyta ihop namn- och klassbyten, inte dagens tickerlista. Välj aktieklassmekanik innan testet jämförs.
2. Fyll i originalbokslut med faktiska publiceringstider från FI och bolagen. Kräv jämförbara skulder, kassaflöde, aktieantal och bolagshändelser, och dokumentera undantag (som banker och utländska rapportvalutor). Saknade uppgifter ska flaggas, inte räknas som noll.
3. Verifiera kurser och skyldigheter per ägt värdepapper, inklusive kontantutdelningar, splittar, avknoppningar och avnoteringsutfall. Nasdaq fungerar som gratis kurskälla för aktuella instrument; gratis täckning för tidigare avnoterade aktiers dagskurser är inte verifierad. Använd inte månadens sista pris som ersättning för saknad handelsdagskurs.
4. Kör fryst modell mot samma breda totalavkastningsindex inklusive kostnader och en obruten testperiod. Visa täckning per urval, och stresstesta den period som aldrig användes för att välja regeln. Piloten kan inte verifiera överavkastning.

Kontroll av aktieägarhändelser för 2024 års simulerade innehav: [årsstämmans utdelningsbeslut](https://www.home.sandvik/en/news-and-media/news/2024/04/sandviks-annual-general-meeting-2024/) och [Skatteverkets Sandvik-historik](https://www.skatteverket.se/privat/skatter/vardepapper/aktiehistorik/s/sandvik.4.dfe345a107ebcc9baf80009467.html).
