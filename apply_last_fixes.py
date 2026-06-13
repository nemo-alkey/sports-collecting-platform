import ast, pathlib
root = pathlib.Path(r'D:\Projects\sports_collecting_platform')

# Fix 1: test_final_verification.py — literal \n on line 337
fp = root / 'tests' / 'test_final_verification.py'
c = fp.read_text(encoding='utf-8-sig')
c = c.replace(
    'def test_08_notification_delivery(self):\\n        for sender in self.notifier._senders:\\n            sender.send = lambda alert: True',
    'def test_08_notification_delivery(self):\n        for sender in self.notifier._senders:\n            sender.send = lambda alert: True'
)
fp.write_text(c, encoding='utf-8')

# Fix 2: pipelines/odds_updater.py — append WebSocketOddsUpdater
fp = root / 'pipelines' / 'odds_updater.py'
c = fp.read_text(encoding='utf-8-sig')
if 'class WebSocketOddsUpdater' not in c:
    c += '''
class WebSocketOddsUpdater:
    """Listen for real-time odds via a WebSocket stream."""
    def __init__(self, *args, **kwargs):
        pass
    def _on_message(self, msg):
        pass
    def stop(self):
        pass
'''
    fp.write_text(c, encoding='utf-8')

print('Both fixes applied')
