# Prețul apartamentelor și riscul seismic – București, Craiova, Galați, Iași

Proiect EDA/ML: dataset de anunțuri de vânzare apartamente din 4 orașe, pentru a prezice prețul pe m² (EUR/m²)
și a vedea dacă riscul seismic al clădirii se vede în preț.

Planul complet (feature-uri, surse, împărțirea pe colegi, reguli comune pentru modele) este în
[`Proiect EDA – dataset apartamente și risc seismic.pdf`](Proiect%20EDA%20%E2%80%93%20dataset%20apartamente%20%C8%99i%20risc%20seismic.pdf).

## Stare la 28 dec. 2026

Testat cu `requests` (fără browser, User-Agent de proiect universitar, 2,5 s între cereri):

| Sursă | Rezultat |
| --- | --- |
| storia.ro | Merge în toate 4 orașele. 20.618 anunțuri în București, 3.194 Iași, 771 Craiova, 610 Galați. Date în `__NEXT_DATA__`; coordonatele și caracteristicile clădirii doar în pagina anunțului. |
| olx.ro | Merge. Date complete în `__PRERENDERED_STATE__` din pagina de rezultate. 63–90% din anunțuri sunt copii Storia (`partner.code = "storia"`). Max. 1.000 de rezultate pe căutare. |
| imobiliare.ro | 403, protejat de DataDome. Exclus. |
| AMCCRS (București) | Listă completă ca JSON: 2.801 clădiri, actualizată 06.10.2026. |
| Primăria Iași | PDF din aprilie 2015, ~400 rânduri, se extrage cu `pdfplumber`. |
| Primăria Galați | Tabel HTML, 62 blocuri (coduri de bloc, fără stradă). |
| Primăria Craiova | Linkul PDF întoarce HTTP 500. De obținut altfel. |
| OpenStreetMap (osmnx) | O interogare pe oraș, 2–8 s. Backend-ul `lz4.overpass-api.de` nu răspundea; scriptul folosește `z.overpass-api.de`. |
| Nominatim | București: găsește clădirea; Iași/Galați: adesea doar strada; codurile de bloc din Galați nu le găsește. |

## Scripturi

```bash
pip install requests osmnx geopy rapidfuzz unidecode pdfplumber pandas
python scripts/access_test.py          # testul de acces pe toate URL-urile
python scripts/probe_sites.py          # totaluri, paginare, copii Storia pe OLX, câmpuri completate
python scripts/storia_sample.py 10     # prototip: 10 anunțuri Storia/oraș -> data/sample_storia_test.csv
python -u scripts/probe_geo.py         # OSM (osmnx) pe orașe + test Nominatim
```

`data/sample_storia_test.csv` conține doar câmpuri structurate și link-ul (fără descrieri, fără date de contact).
