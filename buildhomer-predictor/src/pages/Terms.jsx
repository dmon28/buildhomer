export default function Terms() {
  return (
    <div style={{ minHeight: '100dvh', background: 'var(--bg)', color: 'var(--text)', fontFamily: 'inherit' }}>
      <header style={{ padding: '20px 24px', borderBottom: '1px solid var(--border)', background: 'var(--surface)' }}>
        <a href="/" style={{ textDecoration: 'none', color: 'var(--text)', fontWeight: 800, fontSize: 17 }}>
          🚐 Buildhomer
        </a>
      </header>

      <main style={{ maxWidth: 680, margin: '0 auto', padding: '48px 24px 80px' }}>
        <h1 style={{ fontSize: 28, fontWeight: 800, marginBottom: 8 }}>Terms of Service</h1>
        <p style={{ color: 'var(--muted)', fontSize: 13, marginBottom: 40 }}>
          Last updated: July 13, 2026
        </p>

        {[
          {
            title: '1. Service Description',
            body: `Buildhomer provides a commuter van dispatch service in New York City. By using Buildhomer, you agree to these Terms of Service.`,
          },
          {
            title: '2. Eligibility',
            body: `You must be at least 18 years old to use Buildhomer. By signing in, you confirm you meet this requirement.`,
          },
          {
            title: '3. Account Responsibility',
            body: `You are responsible for maintaining the security of your account. Buildhomer accounts are personal and non-transferable.`,
          },
          {
            title: '4. Booking and Payment',
            body: `Van bookings are subject to availability. Fares are charged as quoted at time of booking. Buildhomer reserves the right to cancel bookings due to vehicle unavailability or safety concerns.`,
          },
          {
            title: '5. Acceptable Use',
            body: `You agree not to misuse the service, attempt to access it through automated means, or use it for any unlawful purpose.`,
          },
          {
            title: '6. Limitation of Liability',
            body: `Buildhomer is not liable for delays caused by traffic, MTA disruptions, or circumstances beyond our control. The service is provided "as is" without warranties of any kind.`,
          },
          {
            title: '7. Changes to Terms',
            body: `We may update these terms at any time. Continued use of the service after changes constitutes acceptance of the new terms.`,
          },
          {
            title: '8. Contact',
            body: `For questions about these Terms, contact us at: legal@buildhomer.com`,
          },
        ].map(({ title, body }) => (
          <section key={title} style={{ marginBottom: 36 }}>
            <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 10 }}>{title}</h2>
            <p style={{ fontSize: 15, lineHeight: 1.7, color: 'var(--muted)', margin: 0 }}>{body}</p>
          </section>
        ))}
      </main>

      <footer style={{ textAlign: 'center', padding: '16px', borderTop: '1px solid var(--border)', color: 'var(--muted)', fontSize: 12 }}>
        Buildhomer · <a href="/privacy" style={{ color: 'var(--accent)', textDecoration: 'none' }}>Privacy Policy</a>
      </footer>
    </div>
  )
}
