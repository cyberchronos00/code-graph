import { gql, useQuery } from '@apollo/client';

const OLD_PING = gql`
  query OldPing {
    oldPing
  }
`;

export function OldPing() {
  const { data } = useQuery(OLD_PING);
  return data;
}
