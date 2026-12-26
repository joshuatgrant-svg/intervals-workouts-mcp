# Intervals.icu workouts for Claude

Tell Claude "give me an easy 40-minute run tomorrow" and it lands on your watch, with every step and target in place.

This is an MCP server: a small program that gives Claude access to your [Intervals.icu](https://intervals.icu) calendar. Claude writes the workout, Intervals.icu sends it to your watch. You run your own copy with your own key, and nobody else sees your data.

Claude can also read your zones, fitness, sleep and past training, so the workouts fit you.

## Does it work with my watch?

| Device | How workouts get there |
|---|---|
| Garmin, COROS, Suunto, Wahoo | Straight from Intervals.icu |
| Apple Watch | Through an iPhone app that imports Intervals.icu workouts, such as HealthFit or Watchletic |
| Polar | Not supported: Polar doesn't let Intervals.icu send workouts |

## Before you start

- **This is unofficial.** It has no connection to Intervals.icu, Anthropic or any watch brand. It uses the official Intervals.icu API.
- **There's no support.** It's a hobby project, shared as it is. If it breaks, you're welcome to fix it and send a pull request.
- **Claude isn't a coach or a doctor.** Check a workout makes sense for you before you do it.

## Set it up on your computer

About 10 minutes. This works with the Claude desktop app, on that computer only. For your phone, see [Use it on your phone](#use-it-on-your-phone).

1. **Install uv**, which runs the server for you: [instructions for Mac, Windows and Linux](https://docs.astral.sh/uv/getting-started/installation/).
2. **Download this project.** Click the green **Code** button above, then **Download ZIP**. Unzip it somewhere it can stay.
3. **Get your Intervals.icu key.** In Intervals.icu, open **Settings**, scroll to **Developer Settings** and copy the API key.
4. **Tell Claude about it.** In the Claude desktop app, open **Settings → Developer → Edit Config**. Put this in the file, with your own folder, key and [timezone](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones):

   ```json
   {
     "mcpServers": {
       "intervals-workouts": {
         "command": "uv",
         "args": ["run", "/full/path/to/intervals-workouts-mcp/server.py"],
         "env": {
           "ICU_API_KEY": "your-key",
           "TZ_NAME": "Europe/London"
         }
       }
     }
   }
   ```

   On Windows, write the path with double backslashes: `C:\\Users\\you\\intervals-workouts-mcp\\server.py`. If the file already lists other servers, add this one beside them.
5. **Quit Claude completely and open it again.** Then ask: "Look at my last two weeks of training."

If Claude says it can't find `uv`, use its full path as the `command`. `which uv` (Mac, Linux) or `where uv` (Windows) shows it.

## Send workouts to your watch

**Garmin, COROS, Suunto, Wahoo:** in Intervals.icu, open **Settings**, connect your device's account and tick **Upload planned workouts**. Only about the next week of workouts is sent. Sync your watch and they appear. On COROS, you may need to add the "Intervals.icu Training Plan" to your calendar in the COROS app.

**Apple Watch:** install an app that imports planned workouts from Intervals.icu, sign in to Intervals.icu inside it, and it passes them to your watch.

## Use it on your phone

For the phone app, the server has to run online. Any host that runs Python works; this is how on [Render](https://render.com).

1. Fork this repository (the **Fork** button above).
2. Make up a long secret: 24 or more letters and digits, no other symbols. A password manager can do it.
3. In Render, choose **New → Blueprint** and pick your fork. Fill in `ICU_API_KEY`, `TZ_NAME` and your secret as `MCP_SECRET`.
4. When it's running, your address is `https://<your-render-address>/<MCP_SECRET>/mcp`.
5. In Claude on the web, add a **custom connector** in the connector settings and paste that address. It then works in the phone app too.

**Treat that address like a password.** Anyone who has it can read and change your training calendar. If it leaks, change `MCP_SECRET` and add the connector again.

A free Render service goes to sleep when it's not used, so the first answer can take a minute.

## Things to ask

- "Look at my last month and plan me an easy week."
- "Make tomorrow's run 5 x 1 km at threshold with 2 minutes easy between."
- "Move Thursday's ride to Friday and cut it to an hour."
- "How did my intervals go today compared with last week?"

## When something goes wrong

| What you see | What to do |
|---|---|
| "ICU_API_KEY is not set" | The key is missing from the config, or Claude wasn't restarted |
| "Intervals.icu 401" or "403" | The key is wrong: copy it again |
| Workout isn't on the watch | Check it's in the next 7 days, **Upload planned workouts** is ticked, no filter hides that sport, and the watch has synced |
| "Intervals parsed 0 steps" | Ask Claude to read the workout syntax guide and fix the workout |
| Everything is a day out | Set `TZ_NAME` to your timezone |

## Did it work?

It's free and it stays free. If it saved you some faff, you can [buy me a coffee](https://buymeacoffee.com/joshgrant).

## Licence

[MIT](LICENSE)
