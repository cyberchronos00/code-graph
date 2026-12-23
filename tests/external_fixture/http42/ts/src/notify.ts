export async function pingStripe() {
  return fetch('https://api.stripe.com/v1/charges')
}

export async function pingPlain() {
  return fetch('http://legacy.example/status')
}

export async function pingEnv() {
  return fetch(`${process.env.PARTNER_URL}/v1/ping`)
}

export async function pingOwnApi() {
  return fetch(`${process.env.API_URL}/books`)
}

export async function pingKeyed() {
  return fetch('https://api.stripe.com/v1/customers', {
    headers: { Authorization: `Bearer ${process.env.STRIPE_SECRET_KEY}` },
  })
}

export async function pingHardcoded() {
  return fetch('https://hooks.example.net/x', {
    headers: { Authorization: 'Bearer fixtureHardcodedKey99' },
  })
}
