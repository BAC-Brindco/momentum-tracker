/**
 * Keep the Render instance warm during Indian working hours.
 *
 * WHY THIS EXISTS
 * ---------------
 * Render's free tier spins a web service down after 15 minutes of inactivity and
 * takes roughly 50 seconds to spin back up. For a dashboard three people open once
 * each morning, that cold start lands on essentially every visit -- the worst
 * possible distribution, because it is the first impression every single day.
 *
 * A Cloudflare Worker cron trigger costs nothing (cron triggers are included on the
 * free plan, 100,000 requests/day) and a request every 10 minutes resets Render's
 * 15-minute idle timer. Net effect: the dashboard is already awake when anyone opens
 * it, and the bill stays at zero.
 *
 * WHY A TIME WINDOW AND NOT 24/7
 * ------------------------------
 * Render grants 750 instance-hours per month per workspace, and a calendar month is
 * about 730 hours. Keeping the service awake around the clock would therefore consume
 * the ENTIRE free allowance, leaving nothing for a second service and risking
 * suspension if the month runs long.
 *
 * The cron below covers 01:00-15:59 UTC, which is 06:30-21:29 IST -- before the
 * market opens until well after anyone would still be looking. That is ~15 hours a
 * day, ~450 instance-hours a month, comfortably inside 750. Outside the window the
 * service sleeps and the first visitor pays the cold start, which at 22:00 is a
 * reasonable trade.
 *
 * Cron expressions are UTC only; Cloudflare has no timezone setting. So the IST
 * window is expressed by subtracting 5h30m, and it does not shift with daylight
 * saving because India does not observe it.
 *
 * WHY IT TARGETS THE onrender.com HOSTNAME, NOT THE CUSTOM DOMAIN
 * ---------------------------------------------------------------
 * A Worker fetching a hostname on its own Cloudflare zone can loop back into the
 * Workers runtime instead of reaching the origin -- which would keep the WORKER warm
 * and leave Render asleep, a failure that looks like success. Pointing straight at
 * the Render hostname bypasses Cloudflare entirely and is unambiguous.
 *
 * WHY /api/ping AND NOT /
 * -----------------------
 * /api/ping is the one unauthenticated route, returns a literal {"ok": true}, and
 * touches no database. / would redirect to /login, and /api/health is gated and runs
 * queries -- warming the instance should not run a query every ten minutes.
 */

const PATH = "/api/ping";

async function wake(env) {
  const target = (env.RENDER_ORIGIN || "").replace(/\/+$/, "");
  if (!target) {
    // No target configured. Say so loudly rather than "succeeding" silently every
    // ten minutes while the instance sleeps.
    console.error("RENDER_ORIGIN is not set; nothing was warmed");
    return { ok: false, reason: "RENDER_ORIGIN unset" };
  }

  const url = `${target}${PATH}`;
  const started = Date.now();
  try {
    const res = await fetch(url, {
      method: "GET",
      headers: { "User-Agent": "momentum-keepalive/1 (cloudflare-worker)" },
      // Never serve this from cache. A cached 200 would report success while the
      // origin stayed asleep -- exactly the illusion this must not create.
      cache: "no-store",
    });
    const ms = Date.now() - started;
    // A slow 200 is the interesting case: it means the instance was ASLEEP and this
    // request paid the cold start. Logged distinctly so the Worker's tail shows
    // whether the schedule is actually keeping it warm or just waking it each time.
    const woke = ms > 5000;
    console.log(
      JSON.stringify({ url, status: res.status, ms, cold_start_observed: woke })
    );
    return { ok: res.ok, status: res.status, ms, cold_start_observed: woke };
  } catch (err) {
    console.error(JSON.stringify({ url, error: String(err), ms: Date.now() - started }));
    return { ok: false, reason: String(err) };
  }
}

export default {
  // Cron trigger. Failures are logged, never thrown: an unhandled throw would mark
  // the invocation failed and retry, and a retry storm against a sleeping instance
  // helps nothing.
  async scheduled(event, env, ctx) {
    ctx.waitUntil(wake(env));
  },

  // Manual check: open the Worker's URL to see what the cron sees. Handy for
  // confirming the origin is right without waiting ten minutes.
  async fetch(request, env) {
    const result = await wake(env);
    return new Response(JSON.stringify(result, null, 2), {
      status: result.ok ? 200 : 503,
      headers: { "content-type": "application/json" },
    });
  },
};
