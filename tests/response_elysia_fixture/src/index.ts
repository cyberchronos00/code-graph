import { Elysia, t } from 'elysia'

const Payment = t.Object({ id: t.String(), status: t.String() })

export const app = new Elysia()
  .model({ payment: Payment, fail: t.Object({ error: t.String() }) })
  .post('/payments', ({ body }) => ({ id: 'pay_1', status: 'ok' }), {
    body: t.Object({ order_id: t.Number(), amount: t.Number() }),
    response: { 200: t.Object({ id: t.String(), status: t.String() }), 422: t.Object({ error: t.String() }) },
  })
  .get('/payments/:id', ({ params }) => ({ id: params.id, status: 'ok' }), {
    response: t.Object({
      id: t.String(),
      status: t.String(),
      note: t.Optional(t.String()),
      cancelled: t.Nullable(t.Boolean()),
    }),
  })
  .post('/refunds', () => ({ id: 'rf_1' }), { response: 'payment' })
  .post('/missing-model', () => ({ id: 'x' }), { response: 'nope' })
