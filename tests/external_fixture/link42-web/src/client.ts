export async function listBooks() {
  return fetch(`${process.env.API_URL}/books`)
}

export async function pingStripe() {
  return fetch('https://api.stripe.com/v1/charges')
}
