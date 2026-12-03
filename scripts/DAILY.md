# Synkroniser PALATE
Den almindelige tråd bogfører efter Master 6.2 og genlæser begge CSV-filer. Den sidste versionsbetingede skrivning til bogfoert.json frigiver den færdige bogføring. Ved delvis bogføring genbruges samme ID og slutbeholdning.

Både den daglige tekniske opgave og den manuelle kommando »Synkroniser PALATE« starter fra en ren checkout af enhatafskum/project-palate, main. Brug den godkendte scripts/sync_palate.js og den officielle Library-downloadhjælper. I Work indlæses hele filens tekst og funktionen kaldes med await new Function("tools", source+";return syncPalate")(tools)({repo,helpers,branch:"main"}). repo og helpers er absolutte stier til checkout og hjælperens scripts-mappe. Library læses kun.

Funktionen genlæser kildekvitteringen, publicerer de samlede ændringer gennem en data-PR efter bestået PQA på præcis head og base, og genlæser main. Ved idle afsluttes den automatiske kørsel med skip_notification og intern SHA. Ved verified kvitteres med registrerings-ID’er, commit og PR. Ved midlertidig fejl genbruges den eksisterende PR ved næste kørsel. Ved datakonflikt standses publicering. En særskilt grøn commitstatus PALATE / offentlig app dokumenterer appkontrol.

Prøveperiode 3.–30. december 2026 kl. 22.30 Europe/Copenhagen. Evaluering 31. december. Søndagskontrollen er uafhængig og skrivebeskyttet.
