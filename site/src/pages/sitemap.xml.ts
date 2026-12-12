export function GET() {
  const pages = [
    { url: 'https://jobplume.com/', changefreq: 'weekly', priority: 1.0 },
    { url: 'https://jobplume.com/#sources', changefreq: 'monthly', priority: 0.8 },
    { url: 'https://jobplume.com/#how', changefreq: 'monthly', priority: 0.7 },
  ]

  const body = `<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
${pages.map(p => `  <url>
    <loc>${p.url}</loc>
    <changefreq>${p.changefreq}</changefreq>
    <priority>${p.priority}</priority>
  </url>`).join('\n')}
</urlset>`

  return new Response(body, {
    headers: { 'Content-Type': 'application/xml' },
  })
}
