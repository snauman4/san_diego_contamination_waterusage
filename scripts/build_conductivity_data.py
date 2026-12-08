"""Rebuild ../sd-conductivity-data.js from CEDEN water chemistry results on data.ca.gov.

Run:  python3 -I scripts/build_conductivity_data.py

Rules
  * every analyte containing "conductiv" (specific and electrical conductivity), matrix samplewater or runoff
  * stations inside lat 32.50..33.51, lon -117.60..-116.08, years 2010 to present
  * mS/cm converted to uS/cm; readings must be above 0 and no more than MAX_US (larger values are unit errors)
  * every station and year value is a true arithmetic average of the individual readings
  * the two USGS reservoirs (Sweetwater, Loveland) are carried over from the existing data file
Needs only the Python standard library and curl.
"""
import collections, json, os, re, subprocess, time, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, '..', 'sd-conductivity-data.js')
API = 'https://data.ca.gov/api/3/action/'
MAX_US = 100000   # seawater is about 52,000

LAKE_RX = {"Lake Henshaw": r"Henshaw", "El Capitan Reservoir": r"El Capitan", "Lake Hodges": r"Hodges",
           "Otay Reservoirs": r"Otay Reservoir", "Lake San Marcos": r"Lake San Marcos", "Whelan Lake": r"Whelan",
           "Kumeyaay Lake": r"Kumeyaay", "Lindo Lake": r"Lindo Lake", "Libby Lake": r"Libby Lake",
           "Chollas Reservoir": r"Chollas Reservoir", "Eagle Scout Lake (Kit Carson Park)": r"Eagle Scout Lake",
           "Big Laguna Lake": r"Big Laguna Lake", "Santee Lakes": r"Santee LRP Lake", "Lake Murray": r"Lake Murray",
           "Lake Miramar": r"Lake Miramar", "Morena Reservoir": r"Morena Reservoir",
           "San Vicente Reservoir": r"San Vicente Res", "Cuyamaca Reservoir": r"Cuyamaca (Res|Lake)|Lake Cuyamaca",
           "Lake Jennings": r"Lake Jennings", "Dixon Lake": r"Dixon Lake", "Lake Wohlford": r"Lake Wohlford",
           "Lake Poway": r"Lake Poway", "Lake Sutherland": r"Lake Sutherland|Sutherland Res", "Barrett Lake": r"Barrett (Lake|Res)"}


def get(action, **params):
    url = API + action + '?' + urllib.parse.urlencode(params)
    for attempt in range(5):
        try:
            raw = subprocess.check_output(['curl', '-sS', '-m', '300', url])
            data = json.loads(raw)
            if data.get('success'):
                return data['result']
            print('   server error:', str(data.get('error'))[:150])
        except (subprocess.CalledProcessError, ValueError) as e:
            print('   request failed:', str(e)[:80])
        time.sleep(5 * (attempt + 1))
    raise SystemExit('Giving up; nothing was written. Run again later.')


def year_rows(rid):
    value = '(CASE WHEN lower("Unit")=\'ms/cm\' THEN "Result"*1000 ELSE "Result" END)'
    sql = f'''SELECT "StationCode","StationName","MatrixName",
        avg("Latitude") AS lat, avg("Longitude") AS lon,
        count(*) FILTER (WHERE {value} <= {MAX_US}) AS n,
        sum({value}) FILTER (WHERE {value} <= {MAX_US}) AS total,
        max({value}) FILTER (WHERE {value} <= {MAX_US}) AS mx,
        count(*) FILTER (WHERE {value} > {MAX_US}) AS dropped
      FROM "{rid}"
      WHERE "Analyte" ILIKE '%conductiv%' AND "MatrixName" IN ('samplewater','runoff')
        AND lower("Unit") IN ('us/cm','ms/cm','umhos/cm','umho/cm')
        AND "Result" > 0 AND "Result" <> 'NaN'
        AND "Latitude" BETWEEN 32.50 AND 33.51 AND "Longitude" BETWEEN -117.60 AND -116.08
      GROUP BY 1,2,3'''
    rows = get('datastore_search_sql', sql=sql)['records']
    if len(rows) >= 32000:
        raise SystemExit('Query hit the row limit; results would be incomplete.')
    return rows


def main():
    resources = get('package_show', id='surface-water-chemistry-results')['resources']
    years = {int(r['name'][:4]): r['id'] for r in resources if r['name'][:4].isdigit() and int(r['name'][:4]) >= 2010}
    stations, dropped = {}, 0
    for year in sorted(years):
        rows = year_rows(years[year])
        print(year, len(rows), 'station groups', flush=True)
        for r in rows:
            dropped += int(r['dropped'])
            n = int(r['n'])
            if not n:
                continue
            s = stations.setdefault(r['StationCode'], dict(name=r['StationName'], n=0, total=0.0, mx=0.0, runoff=0,
                                                           lat=0.0, lon=0.0, yrs=collections.defaultdict(lambda: [0.0, 0])))
            total = float(r['total'])
            s['n'] += n
            s['total'] += total
            s['mx'] = max(s['mx'], float(r['mx']))
            s['lat'] += float(r['lat']) * n
            s['lon'] += float(r['lon']) * n
            s['runoff'] += n if r['MatrixName'] == 'runoff' else 0
            s['yrs'][year][0] += total
            s['yrs'][year][1] += n

    old = open(OUT).read()
    old_lakes = json.JSONDecoder().raw_decode(old[re.search(r'COND_LAKES\s*=\s*', old).end():])[0]
    position = {l['name']: (l['lat'], l['lon']) for l in old_lakes['lakes']}
    position.update({g[0]: (g[1], g[2]) for g in old_lakes['gaps']})

    cond = []
    for s in stations.values():
        cond.append([round(s['lat'] / s['n'], 4), round(s['lon'] / s['n'], 4), s['name'], int(s['runoff'] * 2 > s['n']),
                     round(s['total'] / s['n']), s['n'], round(s['mx']),
                     {str(y): round(t / c) for y, (t, c) in sorted(s['yrs'].items())}])
    cond.sort(key=lambda d: -d[4])

    lakes = [l for l in old_lakes['lakes'] if l['src'] == 'USGS']
    for name, rx in LAKE_RX.items():
        match = [s for s in stations.values() if re.search(rx, s['name'], re.I) and s['total'] / s['n'] >= 20]
        if not match:
            continue
        n = sum(s['n'] for s in match)
        yrs = collections.defaultdict(lambda: [0.0, 0])
        for s in match:
            for y, (t, c) in s['yrs'].items():
                yrs[y][0] += t
                yrs[y][1] += c
        lat, lon = position.get(name) or (round(sum(s['lat'] for s in match) / n, 4), round(sum(s['lon'] for s in match) / n, 4))
        lakes.append(dict(name=name, lat=lat, lon=lon, mean=round(sum(s['total'] for s in match) / n), n=n,
                          mx=round(max(s['mx'] for s in match)),
                          yrs={str(y): round(t / c) for y, (t, c) in sorted(yrs.items())}, src='CEDEN'))
    lakes.sort(key=lambda l: -l['mean'])
    have = {l['name'] for l in lakes}
    gaps = [g for g in old_lakes['gaps'] if g[0] not in have]

    with open(OUT, 'w') as f:
        f.write('/* CEDEN specific/electrical conductance station summaries + lakes. Built by scripts/build_conductivity_data.py\n'
                '   COND rows: [lat,lon,name,isRunoff,meanUScm,nMeasurements,maxUScm,{year:mean}] */\n')
        f.write('const COND=' + json.dumps(cond, separators=(',', ':')) + ';\n')
        f.write('const COND_LAKES=' + json.dumps(dict(lakes=lakes, gaps=gaps), separators=(',', ':')) + ';\n')
    print('stations', len(cond), '| lakes with data', len(lakes), '| lakes without', len(gaps),
          '| readings dropped as unit errors', dropped)


if __name__ == '__main__':
    main()
