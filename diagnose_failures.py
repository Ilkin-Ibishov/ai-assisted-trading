import sqlite3

db = sqlite3.connect('db/trading.db')
db.row_factory = sqlite3.Row

with open('failed_responses_final.txt', 'w', encoding='utf-8') as f:
    for row in db.execute('''
        SELECT agent, ticker, trade_date, model,
               raw_response, raw_prompt, output_tokens
        FROM agent_calls
        WHERE parse_failed = 1
        AND ts > datetime('now', '-30 minutes')
        ORDER BY agent
    '''):
        r = dict(row)
        f.write(f"=== {r['agent']} / {r['ticker']} (Tokens: {r['output_tokens']}) ===\n")
        f.write((r['raw_response'][:1000] if r['raw_response'] else 'EMPTY RESPONSE') + '\n\n')
