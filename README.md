# Project Odyssey

A vintage-map trip planner for the Dec 25 - Jan 1 Las Vegas / Death Valley / LA / Joshua Tree trip.
Static site: no build step and no backend.

## Files
- `index.html` the whole app (markup, CSS and JavaScript)
- `support.js` the small runtime the page needs (keep it next to `index.html`)
- `assets/` map, avatars, logos and photos

## Run locally
Open a terminal in this folder and run `python3 -m http.server 8000`, then visit http://localhost:8000
(opening index.html directly with a file:// address may not work).

## Host on GitHub Pages
1. Create a repository on GitHub and push everything in this folder to it (index.html at the top level).
2. In the repo: Settings > Pages > Build and deployment > Source: "Deploy from a branch", Branch: `main`, folder `/ (root)`.
3. After a minute the site is at `https://<your-username>.github.io/<repo-name>/`.

## Notes
- Weather is fetched live from Open-Meteo (no key). If the request fails it falls back to a saved snapshot.
- Added expenses live in the browser only and reset on refresh.
- The flight status bar is a static snapshot, not a live feed.
- Fonts load from Google Fonts.
