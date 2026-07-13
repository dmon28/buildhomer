export default function Privacy() {
  return (
    <div style={{ minHeight: '100dvh', background: 'var(--bg)', color: 'var(--text)', fontFamily: 'inherit' }}>
      <header style={{ padding: '20px 24px', borderBottom: '1px solid var(--border)', background: 'var(--surface)' }}>
        <a href="/" style={{ textDecoration: 'none', color: 'var(--text)', fontWeight: 800, fontSize: 17 }}>
          🚐 Buildhomer
        </a>
      </header>

      <main style={{ maxWidth: 680, margin: '0 auto', padding: '48px 24px 80px' }}>
        <h1 style={{ fontSize: 28, fontWeight: 800, marginBottom: 8 }}>Privacy Policy</h1>
        <p style={{ color: 'var(--muted)', fontSize: 13, marginBottom: 40 }}>
          Last updated: July 13, 2026
        </p>

        {[
          {
            title: '1. Information We Collect',
            body: `When you sign in with Google, we receive your name and email address from Google's OAuth service. When you use the Commute Predictor, we collect the origin and destination addresses you enter, your desired arrival time, and any van trips you book. This data is used solely to operate the Buildhomer van dispatch service.`,
          },
          {
            title: '2. How We Use Your Information',
            body: `We use your email and name to create and maintain your Buildhomer account. We use your commute addresses to match you with available van routes and to analyze commute demand for route planning. We do not sell your personal information to third parties.`,
          },
          {
            title: '3. Data Storage',
            body: `Your account information and trip history are stored securely in our database (Supabase). Session data is stored in an encrypted, server-side cookie. We retain trip data to improve routing and for operational records.`,
          },
          {
            title: '4. Google OAuth',
            body: `We use Google OAuth 2.0 solely to authenticate your identity. We request only your name, email address, and basic profile information. We do not access your Google Drive, Gmail, Calendar, or any other Google services.`,
          },
          {
            title: '5. Cookies',
            body: `We use a single session cookie to keep you signed in. This cookie is encrypted and stored server-side. We do not use advertising or tracking cookies.`,
          },
          {
            title: '6. Third-Party Services',
            body: `We use Google OAuth for authentication. We use MTA public GTFS-RT feeds for real-time transit data. We do not share your personal data with these services beyond what is required for authentication.`,
          },
          {
            title: '7. Your Rights',
            body: `You may request deletion of your account and associated data at any time by contacting us. You can sign out at any time using the Sign Out button in the app.`,
          },
          {
            title: '8. Contact',
            body: `For privacy questions or data deletion requests, contact us at: privacy@buildhomer.com`,
          },
        ].map(({ title, body }) => (
          <section key={title} style={{ marginBottom: 36 }}>
            <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 10 }}>{title}</h2>
            <p style={{ fontSize: 15, lineHeight: 1.7, color: 'var(--muted)', margin: 0 }}>{body}</p>
          </section>
        ))}
      </main>

      <footer style={{ textAlign: 'center', padding: '16px', borderTop: '1px solid var(--border)', color: 'var(--muted)', fontSize: 12 }}>
        Buildhomer · <a href="/terms" style={{ color: 'var(--accent)', textDecoration: 'none' }}>Terms of Service</a>
      </footer>
    </div>
  )
}
