import { useState, useCallback } from 'react'
import axios from 'axios'

const api = axios.create({ baseURL: '/api' })

const SUBWAY_LINES_BY_KEYWORD = {
  astoria: ['N', 'W'],
  ditmars: ['N', 'W'],
  queens: ['N', 'W', '7'],
  brooklyn: ['L', 'F', 'G'],
  bronx: ['4', '5', '6'],
  manhattan: ['1', '2', '3', '4', '5', '6'],
  'upper west': ['1', '2', '3'],
  harlem: ['2', '3', '4', '5'],
  flushing: ['7'],
  'long island city': ['N', 'W', '7'],
  jackson: ['7'],
}

function guessSubwayLines(address) {
  const lower = (address || '').toLowerCase()
  for (const [kw, lines] of Object.entries(SUBWAY_LINES_BY_KEYWORD)) {
    if (lower.includes(kw)) return lines
  }
  return ['N', 'W']
}

function StatusDot({ status }) {
  const color =
    status === 'good_service' ? 'var(--green)'
    : status === 'delayed' ? 'var(--yellow)'
    : 'var(--red)'
  return (
    <span style={{
      display: 'inline-block',
      width: 8, height: 8,
      borderRadius: '50%',
      background: color,
      marginRight: 6,
      flexShrink: 0,
      boxShadow: `0 0 6px ${color}`,
    }} />
  )
}

function LineBadge({ line, info }) {
  const delayed = info.status !== 'good_service'
  return (
    <div style={{
      display: 'flex',
      alignItems: 'center',
      gap: 8,
      padding: '8px 12px',
      background: 'var(--surface)',
      border: `1px solid ${delayed ? 'var(--yellow)' : 'var(--border)'}`,
      borderRadius: 10,
      fontSize: 13,
    }}>
      <span style={{
        background: delayed ? 'var(--yellow)' : 'var(--green)',
        color: '#000',
        fontWeight: 700,
        fontSize: 12,
        padding: '2px 7px',
        borderRadius: 6,
        minWidth: 24,
        textAlign: 'center',
      }}>{line}</span>
      <StatusDot status={info.status} />
      <span style={{ color: delayed ? 'var(--yellow)' : 'var(--text)', flex: 1 }}>
        {info.summary}
      </span>
    </div>
  )
}

function ResultCard({ icon, label, children, accent, highlight }) {
  return (
    <div style={{
      background: 'var(--surface)',
      border: `1px solid ${highlight ? accent || 'var(--accent)' : 'var(--border)'}`,
      borderRadius: 'var(--radius)',
      padding: '20px 20px 16px',
      boxShadow: highlight ? `0 0 24px ${accent || 'var(--accent)'}22` : 'none',
      position: 'relative',
      overflow: 'hidden',
    }}>
      {highlight && (
        <div style={{
          position: 'absolute',
          top: 0, left: 0, right: 0,
          height: 3,
          background: `linear-gradient(90deg, ${accent || 'var(--accent)'}, transparent)`,
        }} />
      )}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 14 }}>
        <span style={{ fontSize: 20 }}>{icon}</span>
        <span style={{ fontWeight: 700, fontSize: 15, color: 'var(--muted)' }}>{label}</span>
        {highlight && (
          <span style={{
            marginLeft: 'auto',
            background: 'var(--accent)',
            color: '#fff',
            fontSize: 11,
            fontWeight: 700,
            padding: '2px 8px',
            borderRadius: 20,
            letterSpacing: 0.3,
          }}>RECOMMENDED</span>
        )}
      </div>
      {children}
    </div>
  )
}

export default function CommutePredictor() {
  const [form, setForm] = useState({
    home: '',
    work: '',
    arrivalTime: '09:00',
  })
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [booking, setBooking] = useState(false)
  const [booked, setBooked] = useState(false)

  const set = useCallback((key) => (e) =>
    setForm(f => ({ ...f, [key]: e.target.value })), [])

  async function predict(e) {
    e.preventDefault()
    if (!form.home.trim() || !form.work.trim()) {
      setError('Enter both addresses.')
      return
    }
    setError('')
    setLoading(true)
    setResult(null)
    setBooked(false)

    const lines = guessSubwayLines(form.home)

    try {
      const [vanRes, mtaRes] = await Promise.allSettled([
        api.get('/trips/predict-route', {
          params: {
            origin_address: form.home,
            destination_address: form.work,
            desired_arrival_time: form.arrivalTime,
          },
        }),
        api.get('/traffic/mta-status', {
          params: { lines: lines.join(',') },
        }),
      ])

      const van = vanRes.status === 'fulfilled' ? vanRes.value.data : null
      const mta = mtaRes.status === 'fulfilled' ? mtaRes.value.data : null

      setResult({ van, mta, lines })
    } catch (err) {
      setError('Could not reach server. Is the API running?')
    } finally {
      setLoading(false)
    }
  }

  async function bookVan() {
    if (!result?.van) return
    setBooking(true)
    try {
      const pickup = new Date()
      pickup.setMinutes(pickup.getMinutes() + (result.van.van_eta_minutes || 20))
      await api.post('/trips/book', {
        route_id: result.van.route_id || '00000000-0000-0000-0000-000000000001',
        origin_address: form.home,
        destination_work_address: form.work,
        scheduled_pickup_time: pickup.toISOString(),
        subway_line_context: result.lines?.join(','),
      })
      setBooked(true)
    } catch (err) {
      const msg = err?.response?.data?.detail
      if (msg?.toLowerCase().includes('auth') || err?.response?.status === 401) {
        setError('Sign in first — go to /auth/google/login on the API.')
      } else if (err?.response?.status === 404) {
        setError('No active route configured yet. Add a route in the database first.')
      } else {
        setError(msg || 'Booking failed. Try again.')
      }
    } finally {
      setBooking(false)
    }
  }

  const vanData = result?.van
  const mtaData = result?.mta
  const hasDisruption = mtaData?.has_disruption
  const vanRecommended = hasDisruption || (vanData && vanData.van_eta_minutes < 30)

  const subwayMinutes = vanData?.subway_eta_minutes ?? (hasDisruption ? 45 : 32)

  return (
    <div style={{ minHeight: '100dvh', display: 'flex', flexDirection: 'column' }}>

      {/* Header */}
      <header style={{
        padding: '20px 20px 16px',
        borderBottom: '1px solid var(--border)',
        background: 'var(--surface)',
      }}>
        <div style={{ maxWidth: 520, margin: '0 auto', display: 'flex', alignItems: 'center', gap: 10 }}>
          <div style={{
            width: 36, height: 36, borderRadius: 10,
            background: 'linear-gradient(135deg, var(--accent), #a78bfa)',
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            fontSize: 18,
          }}>🚐</div>
          <div>
            <div style={{ fontWeight: 800, fontSize: 17, letterSpacing: -0.3 }}>Buildhomer</div>
            <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: -1 }}>Commute Predictor</div>
          </div>
        </div>
      </header>

      {/* Main */}
      <main style={{
        flex: 1,
        padding: '28px 20px 40px',
        maxWidth: 520,
        margin: '0 auto',
        width: '100%',
      }}>

        {/* Hero */}
        <div style={{ marginBottom: 28, textAlign: 'center' }}>
          <h1 style={{
            fontSize: 'clamp(22px, 6vw, 30px)',
            fontWeight: 800,
            letterSpacing: -0.5,
            lineHeight: 1.2,
            marginBottom: 10,
          }}>
            Beat the subway.<br />
            <span style={{ color: 'var(--accent)' }}>$6 flat, door to door.</span>
          </h1>
          <p style={{ color: 'var(--muted)', fontSize: 14, lineHeight: 1.6 }}>
            Real-time MTA delays + van availability for your exact commute.
          </p>
        </div>

        {/* Form */}
        <form onSubmit={predict} style={{ display: 'flex', flexDirection: 'column', gap: 12, marginBottom: 24 }}>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--muted)', letterSpacing: 0.5, textTransform: 'uppercase' }}>
              🏠 Home address
            </span>
            <input
              type="text"
              placeholder="e.g. 31st St & Ditmars Blvd, Astoria"
              value={form.home}
              onChange={set('home')}
              required
              style={inputStyle}
            />
          </label>

          <label style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--muted)', letterSpacing: 0.5, textTransform: 'uppercase' }}>
              🏢 Work address
            </span>
            <input
              type="text"
              placeholder="e.g. 500 5th Ave, New York"
              value={form.work}
              onChange={set('work')}
              required
              style={inputStyle}
            />
          </label>

          <label style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--muted)', letterSpacing: 0.5, textTransform: 'uppercase' }}>
              ⏰ Need to arrive by
            </span>
            <input
              type="time"
              value={form.arrivalTime}
              onChange={set('arrivalTime')}
              style={{ ...inputStyle, colorScheme: 'dark' }}
            />
          </label>

          {error && (
            <div style={{
              padding: '10px 14px',
              background: '#ef444420',
              border: '1px solid var(--red)',
              borderRadius: 10,
              color: 'var(--red)',
              fontSize: 13,
            }}>
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            style={{
              background: loading ? 'var(--surface2)' : 'linear-gradient(135deg, var(--accent), #a78bfa)',
              color: loading ? 'var(--muted)' : '#fff',
              border: 'none',
              borderRadius: 12,
              padding: '15px 20px',
              fontWeight: 700,
              fontSize: 16,
              marginTop: 4,
              transition: 'opacity 0.15s',
              opacity: loading ? 0.7 : 1,
            }}
          >
            {loading ? '⏳ Checking live data…' : '🔍 Check My Commute'}
          </button>
        </form>

        {/* Results */}
        {result && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14, animation: 'fadeIn 0.3s ease' }}>

            {/* MTA Status */}
            {mtaData && (
              <div>
                <div style={{
                  fontSize: 11,
                  fontWeight: 700,
                  color: 'var(--muted)',
                  letterSpacing: 0.8,
                  textTransform: 'uppercase',
                  marginBottom: 8,
                }}>
                  Live MTA Status
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {Object.entries(mtaData.lines || {}).map(([line, info]) => (
                    <LineBadge key={line} line={line} info={info} />
                  ))}
                </div>
              </div>
            )}

            {/* Subway Option */}
            <ResultCard icon="🚇" label="Subway" accent="var(--yellow)" highlight={!vanRecommended}>
              <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, marginBottom: 6 }}>
                <span style={{ fontSize: 36, fontWeight: 800, letterSpacing: -1 }}>
                  {hasDisruption ? subwayMinutes + '+' : subwayMinutes}
                </span>
                <span style={{ color: 'var(--muted)', fontSize: 15 }}>min estimated</span>
              </div>
              {hasDisruption && (
                <div style={{
                  display: 'flex', alignItems: 'center', gap: 6,
                  color: 'var(--yellow)', fontSize: 13, fontWeight: 500,
                }}>
                  <span>⚠️</span>
                  <span>Delays detected — add buffer time</span>
                </div>
              )}
              {!hasDisruption && (
                <div style={{ color: 'var(--green)', fontSize: 13 }}>
                  ✓ Good service on your lines
                </div>
              )}
              <div style={{ marginTop: 8, color: 'var(--muted)', fontSize: 13 }}>
                Free with MetroCard · Shared with everyone
              </div>
            </ResultCard>

            {/* Van Option */}
            {vanData ? (
              <ResultCard icon="🚐" label="Buildhomer Van" accent="var(--accent)" highlight={vanRecommended}>
                <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, marginBottom: 12 }}>
                  <span style={{ fontSize: 36, fontWeight: 800, letterSpacing: -1 }}>
                    {vanData.van_eta_minutes ?? 18}
                  </span>
                  <span style={{ color: 'var(--muted)', fontSize: 15 }}>min door-to-door</span>
                </div>

                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, marginBottom: 16 }}>
                  {[
                    ['💵 Fare', `$${(vanData.van_fare ?? 6).toFixed(2)} flat`],
                    ['💺 Seats', `${vanData.seats_available ?? '?'} available`],
                    ['🕐 Pickup', vanData.estimated_pickup_time ?? '—'],
                    ['🏁 Dropoff', vanData.estimated_dropoff_time ?? '—'],
                  ].map(([label, value]) => (
                    <div key={label} style={{
                      background: 'var(--surface2)',
                      borderRadius: 10,
                      padding: '10px 12px',
                    }}>
                      <div style={{ fontSize: 11, color: 'var(--muted)', marginBottom: 3 }}>{label}</div>
                      <div style={{ fontWeight: 700, fontSize: 15 }}>{value}</div>
                    </div>
                  ))}
                </div>

                {booked ? (
                  <div style={{
                    textAlign: 'center',
                    padding: '16px',
                    background: '#22c55e18',
                    border: '1px solid var(--green)',
                    borderRadius: 12,
                    color: 'var(--green)',
                    fontWeight: 700,
                    fontSize: 15,
                  }}>
                    ✅ Van booked! Check your SMS for confirmation.
                  </div>
                ) : (
                  <button
                    onClick={bookVan}
                    disabled={booking}
                    style={{
                      width: '100%',
                      background: booking ? 'var(--surface2)' : 'var(--accent)',
                      color: booking ? 'var(--muted)' : '#fff',
                      border: 'none',
                      borderRadius: 12,
                      padding: '15px',
                      fontWeight: 700,
                      fontSize: 16,
                      transition: 'background 0.15s',
                    }}
                  >
                    {booking ? '⏳ Booking…' : '🚐 Book Van — $6 flat'}
                  </button>
                )}
              </ResultCard>
            ) : (
              <ResultCard icon="🚐" label="Buildhomer Van">
                <div style={{ color: 'var(--muted)', fontSize: 14, textAlign: 'center', padding: '10px 0' }}>
                  Van data unavailable — connect the API
                </div>
              </ResultCard>
            )}

            {/* Time savings callout */}
            {vanData && hasDisruption && (
              <div style={{
                background: 'linear-gradient(135deg, #6c63ff18, #a78bfa18)',
                border: '1px solid var(--accent)',
                borderRadius: 'var(--radius)',
                padding: '14px 16px',
                display: 'flex',
                alignItems: 'center',
                gap: 12,
              }}>
                <span style={{ fontSize: 24 }}>⚡</span>
                <div>
                  <div style={{ fontWeight: 700, fontSize: 14 }}>
                    Save ~{Math.max(0, (subwayMinutes) - (vanData.van_eta_minutes ?? 18))} minutes today
                  </div>
                  <div style={{ fontSize: 13, color: 'var(--muted)', marginTop: 2 }}>
                    MTA delays mean the van wins right now.
                  </div>
                </div>
              </div>
            )}

          </div>
        )}
      </main>

      {/* Footer */}
      <footer style={{
        textAlign: 'center',
        padding: '16px 20px',
        borderTop: '1px solid var(--border)',
        color: 'var(--muted)',
        fontSize: 12,
      }}>
        Buildhomer · Real commute data for NYC riders ·{' '}
        <a
          href="/api/docs"
          target="_blank"
          rel="noreferrer"
          style={{ color: 'var(--accent)', textDecoration: 'none' }}
        >
          API docs
        </a>
      </footer>

      <style>{`
        @keyframes fadeIn {
          from { opacity: 0; transform: translateY(10px); }
          to { opacity: 1; transform: translateY(0); }
        }
      `}</style>
    </div>
  )
}

const inputStyle = {
  background: 'var(--surface)',
  border: '1px solid var(--border)',
  borderRadius: 12,
  padding: '13px 16px',
  color: 'var(--text)',
  fontSize: 15,
  width: '100%',
  outline: 'none',
  transition: 'border-color 0.15s',
}
