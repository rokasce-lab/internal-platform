import { Alert } from '@aurora-reactkit/components/alert';
import { Badge } from '@aurora-reactkit/components/badge';
import { Button } from '@aurora-reactkit/components/button';
import { Input } from '@aurora-reactkit/components/input';
import { Link } from '@aurora-reactkit/components/link';
import { Spinner } from '@aurora-reactkit/components/spinner';
import { Stack } from '@aurora-reactkit/components/stack';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@aurora-reactkit/components/table';
import { Text } from '@aurora-reactkit/components/text';
import { useState } from 'react';
import { type Status, SignedOut, products, status } from './api';
import { STATE_BADGE } from './badges';
import { UploadDialog } from './Upload';
import { useLoad } from './useLoad';
import { when } from './when';

type Row = { name: string; status: Status | null };

/** Every stored product, built or not, with its build state. */
export function Products() {
  const [filter, setFilter] = useState('');
  const [creating, setCreating] = useState(false);
  const loaded = useLoad<Row[]>(async () => {
    const names = await products();
    return Promise.all(
      names.map(async (name) => ({
        name,
        status: await status(name).catch((error) => {
          if (error instanceof SignedOut) throw error;
          return null; // removed meanwhile, say: the row stays, without a state
        }),
      })),
    );
  }, []);
  const rows = loaded.data?.filter((row) => row.name.includes(filter.trim().toLowerCase()));

  return (
    <Stack gap="gap-6">
      <Stack direction="horizontal" align={['center']} justify="between" gap="gap-4">
        <Input aria-label="Filter products" placeholder="Filter" wrapperClassName="max-w-sm" value={filter} onChange={(event) => setFilter(event.target.value)} />
        <Button variant="accent" className="shrink-0" onClick={() => setCreating(true)}>
          New product
        </Button>
      </Stack>
      <UploadDialog
        taken={loaded.data?.map((row) => row.name)}
        open={creating}
        onOpenChange={setCreating}
        onUploaded={(name) => {
          window.location.hash = `#/products/${encodeURIComponent(name)}`;
        }}
      />
      {loaded.loading && !loaded.data && <Spinner />}
      {loaded.error && <Alert variant="critical" heading="Can't list the products" description={loaded.error.message} />}
      {loaded.data?.length === 0 && (
        <Text variant="bodyMd">No products yet. A product appears with its first push.</Text>
      )}
      {rows && loaded.data && loaded.data.length > 0 && (
        <Table tableTitle="Products">
          <TableHeader>
            <TableHead>Product</TableHead>
            <TableHead>Build</TableHead>
            <TableHead>Built</TableHead>
            <TableHead>Why</TableHead>
          </TableHeader>
          <TableBody>
            {rows.map(({ name, status }) => (
              <TableRow key={name}>
                <TableCell>
                  <Link href={`#/products/${encodeURIComponent(name)}`}>{name}</Link>
                </TableCell>
                <TableCell>
                  {status && (
                    <Badge variant={STATE_BADGE[status.state]} appearance="subtle">
                      {status.state}
                    </Badge>
                  )}
                </TableCell>
                <TableCell>{when(status?.built_at ?? null)}</TableCell>
                <TableCell>{status?.reason}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </Stack>
  );
}
