import { Client } from 'ldapts'
import { Issuer } from 'openid-client'
import radius from 'radius'

export async function loginLdap(req: { query: { uid: string } }, password: string) {
  const client = new Client({ url: 'ldap://dir.ts.example:389' })
  await client.bind('cn=admin,dc=example', 'fixture-ts-ldap-literal-pw')
  const uid = req.query.uid
  await client.search('dc=example', { filter: `(uid=${uid})` })
  await client.unbind()
}

export async function loginLdapTls(uid: string) {
  const client = new Client({ url: 'ldap://dir.ts.starttls.example:389' })
  await client.startTLS()
  await client.bind('cn=admin,dc=example', process.env.LDAP_BIND_PASSWORD as string)
  await client.search('dc=example', { filter: `(uid=${uid})` })
}

export async function loginLdaps() {
  const client = new Client({ url: 'ldaps://dir.ts.ldaps.example:636' })
  await client.bind('cn=admin,dc=example', process.env.LDAP_BIND_PASSWORD as string)
}

export async function loginOidc() {
  const issuer = await Issuer.discover('https://idp.ts.example')
  const client = new issuer.Client({
    client_id: 'app',
    client_secret: process.env.OIDC_CLIENT_SECRET,
    redirect_uris: ['https://app.example/callback'],
  })
  return client.authorizationUrl({ scope: 'openid profile' })
}

export async function loginOidcInsecure() {
  const issuer = await Issuer.discover('https://idp.ts.insecure.example')
  const client = new issuer.Client({
    client_id: 'app',
    client_secret: process.env.OIDC_CLIENT_SECRET,
    redirect_uris: ['https://app.example/callback'],
  })
  return client.callback('https://app.example/callback', {}, { checks: ['none'] })
}

export function loginRadius(user: string, password: string) {
  const host = 'radius.ts.env.example'
  return radius.encode({
    code: 'Access-Request',
    host,
    secret: process.env.RADIUS_SECRET,
    identifier: 1,
    attributes: [['User-Name', user], ['User-Password', password]],
  })
}

export function loginRadiusLiteral(user: string, password: string) {
  const host = 'radius.ts.literal.example'
  return radius.encode({
    code: 'Access-Request',
    host,
    secret: 'fixture-ts-radius-literal-secret',
    identifier: 1,
    attributes: [['User-Name', user], ['User-Password', password]],
  })
}
