# Offentligt stickprov för handel den 8 december 2026

Kontrollerat 9 december. Exemplen valdes från offentliga instrumentmeddelanden. Ingen koppling till de privata felgrupperna förutsätts.

| Instrument | Daterat belägg som går att återfinna | Rå OHLC och antal omsatta aktier den 8 december |
|---|---|---|
| Atlas Copco A/B, Stockholm, SE0017486889 / SE0017486897 | Nasdaq anger 13 maj 2022 som första dag med dessa ISIN och 12 maj som sista dag med respektive tidigare ISIN. Skatteverket specificerar fyra ordinarie aktier och en separat inlösenaktie om 8 kr per gammal aktie. Datumet gäller ISIN-bytet. | Nasdaqs öppna A-sida identifierade rätt instrument men saknade läsbara historiska prisrader. Ingen verifierad dagsstapel för A eller B. |
| Vertiseit B, First North, SE0012481133 | Emittenten anger 28 maj 2019 som första dag på First North. Meddelandet den 3 december 2026 anger planerat listbyte 11 december med samma ISIN. | Sekundärkällan MarketScreener visar 69,40 SEK den 8 december och 7 000 i dagsvolym. Den redovisar även 486 000 kr i omsättning. Ingen börsverifierad rå OHLCV-rad. |
| Svea Mining, Spotlight, SE0030252599 | Marknadsplatsen anger första handel 27 oktober 2026 och orderbok 546141. | Instrumentinformationen saknade daterad OHLCV. Visat antal aktier saknar kunskapsdatum för historiskt börsvärde. |
| Valuno Group, NGM, SE0010662585 | NGM-meddelande 26-94 anger återupptagen handel den 1 december 2026 kl. 09.00 CET, marknad NSME. | Återupptagningsdatum verifierar varken ursprungligt noteringsdatum eller ett genomfört avslut 8 december. |

[Atlas Copco, Nasdaq om ISIN](https://www.nasdaq.com/press-release/split-with-redemption-and-change-of-isin-for-atlas-copco-ab-66-22-2022-05-10), [Nasdaqs aktiesida](https://www.nasdaq.com/european-market-activity/shares/atco-a?id=TX63), [Skatteverket om inlösen](https://www.skatteverket.se/privat/skatter/vardepapper/aktiehistorik/a/atlascopco.4.dfe345a107ebcc9baf80009938.html), [Vertiseits aktiesida](https://vertiseit.com/the-share/), [emittentens meddelande](https://www.mfn.se/a/vertiseit/vertiseit-receives-conditional-approval-for-listing-on-nasdaq-stockholm), [sekundärt kursstickprov](https://www.marketscreener.com/quote/stock/VERTISEIT-AB-59029899/quotes/), [Spotlight](https://www.spotlightstockmarket.com/en/companies/irtrade?InstrumentId=XSAT0000546141), [NGM:s meddelanden](https://news.cision.com/ngm-market-notice).

## OMXSGI

Investing.com visar en uttrycklig historisk dagsrad med slutvärdet 618,20, högsta 622,36 och lägsta 617,65. De tre värdena stämmer med Nasdaqs daterade sidhuvud. FRED:s öppnade Nasdaq-serie slutade vid 618,61 den 7 december. Slutvärdet för 8 december har därmed stöd i en daterad sekundärkälla. Primärtabellens slutrad för 8 december återstår. [Historisk dagsrad](https://www.investing.com/indices/omx-stockholm_gi-historical-data), [Nasdaq](https://indexes.nasdaqomx.com/Index/History/OMXSGI), [FRED](https://fred.stlouisfed.org/series/NASDAQOMXSGI).

## Reproduktion och räckvidd

Kör `python research/sweden_public_session.py 2026-12-08` för att kontrollera FRED:s datumrad och räkna datumträffar bland statiska länkar i Nasdaqs post-trade-katalog. Vid provet gav båda direkta HTTP-anropen ProxyError i Codex-miljön. Den alternativa webbläsningen tillät dokumentkontrollerna ovan. Noll länkar i HTML skulle bara beskriva sidans läsbara länkar. Ordinarie svensk körning startades inte.

Offentliga bolags- och börsmeddelanden kan redan idag verifiera daterade identitetsbyten, handelsstarter och enskilda händelser. Den fria [Nasdaq-katalogen](https://tradereports.nasdaq.com/shares/trade-reports/post-trade) anger 48 timmars lagring. För kommande handelsdagar behöver minuternas originalfiler bevaras inom den tiden och kontrolleras för luckor, handelstyp, auktioner och rättelser innan rå OHLC och volym kan godkännas. Äldre perioder kräver sparade original eller en tillåten historisk källa. Stickprovet styrker inte en fullständig historisk datakälla, utdelningskalender, emittentkapital eller betald avräkning.

Patchen läser samma temporära se-daily-quotes direkt efter sweden_quotes.py och före sweden_paper.py. Den fristående kontrollen använder varken arkivet eller nyckeln. Misslyckad diagnostik påverkar inte ordinarie körning. Jämförelse av workflow-strukturen visade att borttagning av enbart diagnossteget ger ursprunglig definition. Det exakta skalsteget kördes med en syntetisk observation och en saknad First North-kursfil och gav datum, totalsumma 1 och SSME/missing_file 1 utan ISIN. Produktionsuniversum och handelsregler är oförändrade.
