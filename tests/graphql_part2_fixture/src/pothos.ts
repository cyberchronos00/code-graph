import SchemaBuilder from '@pothos/core';

const builder = new SchemaBuilder({});

builder.queryField('pothosBooks', (t) =>
  t.field({
    type: ['String'],
    resolve: () => [],
  }),
);

builder.mutationField('pothosAdd', (t) =>
  t.field({
    type: 'String',
    resolve: () => 'ok',
  }),
);

builder.objectType('Shelf', {
  fields: (t) => ({
    code: t.field({
      type: 'String',
      resolve: (shelf) => shelf.code,
    }),
  }),
});
