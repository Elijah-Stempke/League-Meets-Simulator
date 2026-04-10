# League Simulator

Simulate high school track and field league meets with live Athletic.net data.

## Setup

1. Install dependencies:
   ```
   pip install -r requirements.txt
   ```

2. Make sure Google Chrome is installed on your PC (used for scraping).

3. Run the app:
   ```
   python app.py
   ```

4. Open your browser to: http://localhost:5000

## Sharing with others (optional)

To let others access the app over the internet, install ngrok:
- Download from https://ngrok.com
- Run: `ngrok http 5000`
- Share the generated URL

## Project Structure

```
league-simulator/
├── app.py           # Flask backend + all API routes
├── database.py      # SQLite schema, scoring logic, helpers
├── scraper.py       # Athletic.net scraper (Selenium + BeautifulSoup)
├── requirements.txt
├── static/
│   ├── app.js       # Frontend — all UI, drag-and-drop, state
│   └── style.css    # Styles
└── templates/
    └── index.html   # Main HTML shell
```

## How to use

1. Click **+** in the sidebar to create a league
2. Enter a league name and the Athletic.net team IDs for your 5 teams
   - Find the team ID in the URL: athletic.net/team/**12345**/track-and-field
3. Once created, hover over a team in the sidebar and click **↻ Sync** to pull season bests
4. Click any dual meet to view event-by-event projections
5. Drag athletes up/down to simulate upsets — scores update live
6. Use **Mark actual winner** after a real meet is complete
7. Click the league name to view standings with the projections toggle

## Notes

- The scraper pulls the current **season's** bests from each team's Athletic.net page
- Top 3 athletes per individual event, 1 relay entry per team
- Scraping runs in the background — a status toast will appear while it's running
- All data is stored locally in `league_simulator.db`
