// Supabase Edge Function — swift-processor (RETIRED)
//
// This was the historical name of the semantic-search function. The app was
// repointed to `search` in Sept 2026. The old copy kept serving titles, authors
// and text passages with no passphrase check, which sidestepped the access
// control on `search` (docs/gdpr-review.md §1 #10). It now answers 410 Gone and
// points to the new endpoint. The full old code is in git history.

const CORS = {
  "Access-Control-Allow-Origin":  "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type, x-app-key",
  "Access-Control-Max-Age":       "86400",
};

Deno.serve((req) => {
  if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
  const newUrl = new URL(req.url);
  newUrl.pathname = newUrl.pathname.replace(/swift-processor\/?$/, "search");
  return Response.json(
    { error: `This endpoint is retired. In ⚙ settings, set the semantic search URL to ${newUrl.origin}${newUrl.pathname}` },
    { status: 410, headers: CORS },
  );
});
