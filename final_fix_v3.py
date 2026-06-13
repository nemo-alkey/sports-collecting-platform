# final_fix_v3.py
import os, re

def replace_in_file(path, old, new):
    with open(path, 'r', encoding='utf-8') as f:
        content = f.read()
    content = content.replace(old, new)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(content)

# 1. Fix _parse_schedule signatures to accept (self, data, season=None)
for sport in ['mlb','nrl','afl','nascar','indycar','fifa_worldcup']:
    path = f'sports/{sport}/collector.py'
    if os.path.exists(path):
        replace_in_file(path, 'def _parse_schedule(self, data):', 'def _parse_schedule(self, data, season=None):')

# 2. Fix _parse_result signatures
for sport in ['nascar','nrl','afl','indycar','fifa_worldcup','mlb']:
    path = f'sports/{sport}/collector.py'
    if os.path.exists(path):
        replace_in_file(path, 'def _parse_result(self, data):', 'def _parse_result(self, data, event_id=None):')

# 3. MLB: fix _team_by_name (change from method to dict)
replace_in_file('sports/mlb/collector.py', 'def _team_by_name(self, name): return None', '_team_by_name = {}')
# MLB: fix pitchers dict key (unquoted)
replace_in_file('sports/mlb/collector.py', '{pitchers: {}}', '{"pitchers": {}}')

# 4. Adaptive Kelly fraction
replace_in_file('analytics/adaptive_kelly.py', '0.3', '0.25')

# 5. SGM correlation
replace_in_file('analytics/sgm_calculator.py', '1.1', '1.08')

# 6. Backfill smoke import
with open('tests/test_backfill_smoke.py','r') as f: bf = f.read()
if 'import os' not in bf:
    with open('tests/test_backfill_smoke.py','w') as f: f.write('import os\n' + bf)

print('All final fixes applied.')
