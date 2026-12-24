import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { z } from 'zod';

// Charts in answers: the orchestrator writes a ```chart fenced block holding a
// JSON spec (format in agent-chat's definitions.py). Anything that doesn't parse
// or validate is shown as the raw block, so a bad spec never hides the data.

/** Categorical slots in fixed order, validated for colour-vision deficiency on a white surface. */
const SERIES_COLORS = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647'];
const PIE_MAX_SLICES = 6;

export const chartSpec = z.object({
  type: z.enum(['bar', 'line', 'area', 'pie']),
  title: z.string().optional(),
  x: z.string(),
  y: z.array(z.string()).min(1).max(SERIES_COLORS.length),
  labels: z.record(z.string(), z.string()).optional(),
  stacked: z.boolean().optional(),
  unit: z.string().optional(),
  data: z.array(z.record(z.string(), z.union([z.string(), z.number(), z.null()]))).min(1).max(500),
});
export type ChartSpec = z.infer<typeof chartSpec>;

export function parseChart(source: string): ChartSpec | null {
  try {
    const result = chartSpec.safeParse(JSON.parse(source));
    return result.success ? result.data : null;
  } catch {
    return null;
  }
}

/** Full form for tooltips (12.3K EUR); `short` leaves a currency or unit code to the caption. */
function formatter(unit?: string, short = false) {
  const nf = new Intl.NumberFormat('en', { maximumFractionDigits: 2, notation: 'compact' });
  return (value: unknown) => {
    if (short && unit && unit !== '%' && unit.length > 1) return typeof value === 'number' ? nf.format(value) : String(value ?? '');
    if (typeof value !== 'number') return String(value ?? '');
    const n = nf.format(value);
    if (!unit) return n;
    return unit === '%' || unit.length > 1 ? `${n}${unit === '%' ? '%' : ` ${unit}`}` : `${unit}${n}`;
  };
}

export function ChartBlock({ spec }: { spec: ChartSpec }) {
  const label = (key: string) => spec.labels?.[key] ?? key;
  const format = formatter(spec.unit);
  const tick = formatter(spec.unit, true);
  const codeUnit = spec.unit && spec.unit !== '%' && spec.unit.length > 1 ? spec.unit : undefined;
  const many = spec.y.length > 1;
  const axisProps = { tick: { fill: '#666666', fontSize: 12 }, stroke: '#d0d0d0' };
  const common = { data: spec.data, margin: { top: 8, right: 16, bottom: 0, left: 0 } };
  const tooltip = (
    <Tooltip
      formatter={(value, name) => [format(value), label(String(name))]}
      contentStyle={{ borderRadius: 8, borderColor: '#e3e3e3', fontSize: 13 }}
    />
  );
  const legend = many ? <Legend itemSorter={null} formatter={value => <span style={{ color: '#191919' }}>{label(String(value))}</span>} /> : null;
  const grid = <CartesianGrid vertical={false} stroke="#eeeeee" />;
  const xAxis = <XAxis dataKey={spec.x} {...axisProps} />;
  const yAxis = <YAxis tickFormatter={tick} width={56} {...axisProps} />;

  let chart: React.ReactElement;
  if (spec.type === 'pie') {
    const key = spec.y[0];
    // A pie past a handful of slices is unreadable: fold the rest into "Other".
    const sorted = [...spec.data].sort((a, b) => Number(b[key] ?? 0) - Number(a[key] ?? 0));
    const slices =
      sorted.length <= PIE_MAX_SLICES
        ? sorted
        : [
            ...sorted.slice(0, PIE_MAX_SLICES - 1),
            {
              [spec.x]: 'Other',
              [key]: sorted.slice(PIE_MAX_SLICES - 1).reduce((sum, row) => sum + Number(row[key] ?? 0), 0),
            },
          ];
    chart = (
      <PieChart>
        <Pie data={slices} dataKey={key} nameKey={spec.x} innerRadius="55%" outerRadius="85%" stroke="#ffffff" strokeWidth={2}>
          {slices.map((_, i) => (
            <Cell key={i} fill={SERIES_COLORS[i]} />
          ))}
        </Pie>
        <Tooltip formatter={value => format(value)} contentStyle={{ borderRadius: 8, borderColor: '#e3e3e3', fontSize: 13 }} />
        <Legend itemSorter={null} formatter={value => <span style={{ color: '#191919' }}>{String(value)}</span>} />
      </PieChart>
    );
  } else if (spec.type === 'bar') {
    chart = (
      <BarChart {...common} barGap={2}>
        {grid}
        {xAxis}
        {yAxis}
        {tooltip}
        {legend}
        {spec.y.map((key, i) => (
          <Bar
            key={key}
            dataKey={key}
            name={key}
            fill={SERIES_COLORS[i]}
            stackId={spec.stacked ? 'stack' : undefined}
            radius={!spec.stacked || i === spec.y.length - 1 ? [4, 4, 0, 0] : 0}
            stroke={spec.stacked ? '#ffffff' : undefined}
            strokeWidth={spec.stacked ? 2 : 0}
            maxBarSize={48}
          />
        ))}
      </BarChart>
    );
  } else if (spec.type === 'area') {
    chart = (
      <AreaChart {...common}>
        {grid}
        {xAxis}
        {yAxis}
        {tooltip}
        {legend}
        {spec.y.map((key, i) => (
          <Area
            key={key}
            dataKey={key}
            name={key}
            type="monotone"
            stroke={SERIES_COLORS[i]}
            strokeWidth={2}
            fill={SERIES_COLORS[i]}
            fillOpacity={spec.stacked ? 0.85 : 0.15}
            stackId={spec.stacked ? 'stack' : undefined}
          />
        ))}
      </AreaChart>
    );
  } else {
    chart = (
      <LineChart {...common}>
        {grid}
        {xAxis}
        {yAxis}
        {tooltip}
        {legend}
        {spec.y.map((key, i) => (
          <Line
            key={key}
            dataKey={key}
            name={key}
            type="monotone"
            stroke={SERIES_COLORS[i]}
            strokeWidth={2}
            dot={spec.data.length <= 24 ? { r: 4, strokeWidth: 2, stroke: '#ffffff', fill: SERIES_COLORS[i] } : false}
            activeDot={{ r: 5, strokeWidth: 2, stroke: '#ffffff' }}
          />
        ))}
      </LineChart>
    );
  }

  return (
    <figure className="chart">
      {(spec.title || codeUnit) && (
        <figcaption>
          {spec.title}
          {codeUnit && spec.type !== 'pie' && <span className="muted"> · {codeUnit}</span>}
        </figcaption>
      )}
      <div className="chart-plot">
        <ResponsiveContainer width="100%" height="100%">
          {chart}
        </ResponsiveContainer>
      </div>
      <details className="chart-table">
        <summary>Show data</summary>
        <table>
          <thead>
            <tr>
              <th>{label(spec.x)}</th>
              {spec.y.map(key => (
                <th key={key}>{label(key)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {spec.data.map((row, i) => (
              <tr key={i}>
                <td>{String(row[spec.x] ?? '')}</td>
                {spec.y.map(key => (
                  <td key={key}>{typeof row[key] === 'number' ? (row[key] as number).toLocaleString('en') : String(row[key] ?? '')}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
