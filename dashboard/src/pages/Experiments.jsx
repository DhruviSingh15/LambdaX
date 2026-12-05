import React, { useEffect, useState } from 'react';
import axios from 'axios';
import { ScatterChart, Scatter, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, LabelList, Cell } from 'recharts';

const Experiments = () => {
  const [data, setData] = useState(null);

  useEffect(() => {
    const fetchExp = async () => {
      try {
        const res = await axios.get('http://localhost:8000/api/dashboard/experiments');
        setData(res.data.phase9);
      } catch (err) {
        console.error(err);
      }
    };
    fetchExp();
  }, []);

  if (!data || data.length === 0) return <div className="p-4 text-secondary">Loading experiment data...</div>;

  const policyLabels = {
    'reactive': 'Reactive',
    'predictive_ema': 'Predictive (EMA)',
    'predictive_hybrid': 'Predictive (Hybrid ML)',
    'mpc': 'Model Predictive Control (MPC)',
    'adaptive': 'Adaptive (LambdaX)'
  };

  const policyColors = {
    'reactive': '#8c92ac',
    'predictive_ema': '#8c92ac',
    'predictive_hybrid': '#4ade80',
    'mpc': '#facc15',
    'adaptive': '#66fcf1'
  };

  const paretoData = data.map(d => ({
    name: policyLabels[d.policy] || d.policy,
    cost: d.cost,
    p99: d.p99,
    fill: policyColors[d.policy] || '#ffffff'
  })).filter(d => d.p99 < 20000); // Filter out massive anomalies like EMA on mixed workloads

  const adaptiveData = data.find(d => d.policy === 'adaptive') || { cost: 0, sla: 0, p99: 0, cs: 0, re: 0 };
  const mpcData = data.find(d => d.policy === 'mpc') || { cost: 0, sla: 0, p99: 0, cs: 0, re: 0 };

  return (
    <div>
      <h1>Phase 9 Research Evidence</h1>
      <p className="subtitle">Cost-SLA Trade-offs Across 15 Paired Runs (Mean Per-Run Performance)</p>

      <div className="card mb-8">
        <h2>Policy Comparison (Mean Across All Workloads)</h2>
        <table className="data-table mt-4">
          <thead>
            <tr>
              <th>Policy</th>
              <th>Mean Cost ↓</th>
              <th>Mean P50 Latency ↓</th>
              <th>Mean P99 Latency ↓</th>
              <th>Mean SLA Compliance ↑</th>
              <th>Mean Cold Starts ↓</th>
              <th>Resource Efficiency ↑</th>
            </tr>
          </thead>
          <tbody>
            {data.map((row) => (
              <tr key={row.policy} style={row.policy === 'adaptive' ? { backgroundColor: 'rgba(102, 252, 241, 0.05)' } : {}}>
                <td style={{ 
                  color: row.policy === 'adaptive' ? 'var(--accent-color)' : (row.policy === 'mpc' ? 'var(--warning-color)' : 'inherit'),
                  fontWeight: row.policy === 'adaptive' ? 'bold' : 'normal'
                }}>
                  {policyLabels[row.policy] || row.policy}
                </td>
                <td style={{ fontWeight: row.policy === 'adaptive' ? 'bold' : 'normal' }}>{row.cost.toFixed(1)}</td>
                <td style={{ fontWeight: row.policy === 'adaptive' ? 'bold' : 'normal' }}>{row.p50 ? row.p50.toFixed(1) : '—'}</td>
                <td style={{ fontWeight: row.policy === 'adaptive' ? 'bold' : 'normal' }}>
                  {row.policy === 'predictive_ema' ? (
                    <span title="Observed anomaly: One Phase 9 EMA run experienced extreme queueing, producing a very large P99. This value is retained in the aggregate results.">
                      {row.p99.toFixed(1)} <span style={{ color: 'var(--warning-color)', cursor: 'help' }}>⚠️</span>
                    </span>
                  ) : (
                    row.p99.toFixed(1)
                  )}
                </td>
                <td style={{ fontWeight: row.policy === 'adaptive' ? 'bold' : 'normal' }}>{row.sla.toFixed(1)}%</td>
                <td style={{ fontWeight: row.policy === 'adaptive' ? 'bold' : 'normal' }}>{row.cs.toFixed(1)}%</td>
                <td style={{ fontWeight: row.policy === 'adaptive' ? 'bold' : 'normal' }}>{row.re ? row.re.toFixed(3) : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>

        <div className="mt-8" style={{ background: 'rgba(0,0,0,0.2)', padding: '1.5rem', borderRadius: '8px' }}>
          <h3 className="mb-4">What the results tell us</h3>
          
          <div className="grid-2">
            <div>
              <h4 className="mb-2 text-secondary">RESOURCE COST (Container-s)</h4>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem', fontFamily: 'monospace' }}>
                {[...data].sort((a, b) => a.cost - b.cost).map(d => (
                  <div key={`bar-${d.policy}`} style={{ display: 'flex', alignItems: 'center' }}>
                    <div style={{ width: '100px', fontSize: '0.8rem', color: d.policy === 'adaptive' ? 'var(--accent-color)' : 'var(--text-color)' }}>
                      {policyLabels[d.policy].split(' ')[0]}
                    </div>
                    <div style={{ flex: 1, height: '12px', background: 'rgba(255,255,255,0.1)', borderRadius: '2px', overflow: 'hidden', marginRight: '1rem' }}>
                      <div style={{ width: `${(d.cost / 350) * 100}%`, height: '100%', background: policyColors[d.policy] }}></div>
                    </div>
                    <div style={{ width: '60px', fontSize: '0.9rem' }}>{d.cost.toFixed(1)}s</div>
                  </div>
                ))}
              </div>
              <div className="text-secondary mt-2" style={{ fontSize: '0.8rem', textAlign: 'center' }}>↓ Lower is better</div>
            </div>

            <div>
              <h4 className="mb-2 text-secondary">ADAPTIVE vs MPC TRADE-OFF</h4>
              <table className="data-table" style={{ fontSize: '0.9rem' }}>
                <thead>
                  <tr>
                    <th>Metric</th>
                    <th>Adaptive (LambdaX)</th>
                    <th>MPC</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>Cost</td>
                    <td style={{ color: 'var(--success-color)' }}>✓ Lower</td>
                    <td style={{ color: 'var(--danger-color)' }}>✗ Higher</td>
                  </tr>
                  <tr>
                    <td>Cold starts</td>
                    <td style={{ color: 'var(--success-color)' }}>✓ Lower</td>
                    <td style={{ color: 'var(--danger-color)' }}>✗ Higher</td>
                  </tr>
                  <tr>
                    <td>SLA compliance</td>
                    <td style={{ color: 'var(--danger-color)' }}>✗ Lower</td>
                    <td style={{ color: 'var(--success-color)' }}>✓ Higher</td>
                  </tr>
                  <tr>
                    <td>P99 latency</td>
                    <td style={{ color: 'var(--danger-color)' }}>✗ Higher</td>
                    <td style={{ color: 'var(--success-color)' }}>✓ Lower</td>
                  </tr>
                  <tr>
                    <td>Resource efficiency</td>
                    <td style={{ color: 'var(--success-color)' }}>✓ Higher</td>
                    <td style={{ color: 'var(--danger-color)' }}>✗ Lower</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <h2>Pareto Frontier (Cost vs P99)</h2>
          <div className="text-secondary mt-2" style={{ fontSize: '0.85rem', fontFamily: 'monospace' }}>
            ← Lower cost is better <br/>
            ↓ Lower P99 is better
          </div>
          <div style={{ height: '300px', marginTop: '1rem' }}>
            <ResponsiveContainer width="100%" height="100%">
              <ScatterChart margin={{ top: 20, right: 30, left: 10, bottom: 20 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#333d4b" />
                <XAxis type="number" dataKey="cost" name="Cost" stroke="#8c92ac" domain={['dataMin - 10', 'dataMax + 10']} label={{ value: 'Cost (s)', position: 'bottom', fill: '#8c92ac' }} />
                <YAxis type="number" dataKey="p99" name="P99" stroke="#8c92ac" domain={['dataMin - 200', 'dataMax + 200']} label={{ value: 'P99 (ms)', angle: -90, position: 'insideLeft', fill: '#8c92ac' }} />
                <Tooltip cursor={{ strokeDasharray: '3 3' }} contentStyle={{ backgroundColor: '#1f2833', border: '1px solid #333d4b' }} />
                <Scatter name="Policies" data={paretoData}>
                  {paretoData.map((entry, index) => (
                    <Cell key={`cell-${index}`} fill={entry.fill} />
                  ))}
                  <LabelList dataKey="name" position="top" fill="#c5c6c7" fontSize={12} offset={10} />
                </Scatter>
              </ScatterChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="card">
          <h2>The Cost vs. SLA Trade-off</h2>
          <div className="mt-4" style={{ lineHeight: '1.6' }}>
            <p className="mb-4">
              The benchmark results reveal a significant multi-objective trade-off. 
              <strong> LambdaX occupies a distinct point on the cost–performance frontier: it reduces infrastructure consumption by accepting bounded SLA degradation through controlled queueing.</strong>
            </p>
            
            <h4 className="mb-2 mt-4 text-secondary">LambdaX vs MPC</h4>
            <table className="data-table" style={{ fontSize: '0.9rem' }}>
              <thead>
                <tr>
                  <th></th>
                  <th>LambdaX Adaptive</th>
                  <th>MPC</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>Infrastructure cost</td>
                  <td style={{ fontWeight: 'bold' }}>{adaptiveData.cost.toFixed(1)}s</td>
                  <td>{mpcData.cost.toFixed(1)}s</td>
                </tr>
                <tr>
                  <td>SLA compliance</td>
                  <td>{adaptiveData.sla.toFixed(1)}%</td>
                  <td style={{ fontWeight: 'bold' }}>{mpcData.sla.toFixed(1)}%</td>
                </tr>
                <tr>
                  <td>P99 latency</td>
                  <td>{adaptiveData.p99.toFixed(1)}ms</td>
                  <td style={{ fontWeight: 'bold' }}>{mpcData.p99.toFixed(1)}ms</td>
                </tr>
                <tr>
                  <td>Cold starts</td>
                  <td style={{ fontWeight: 'bold' }}>{adaptiveData.cs.toFixed(1)}%</td>
                  <td>{mpcData.cs.toFixed(1)}%</td>
                </tr>
                <tr>
                  <td>Resource efficiency</td>
                  <td style={{ fontWeight: 'bold' }}>{adaptiveData.re ? adaptiveData.re.toFixed(3) : '—'}</td>
                  <td>{mpcData.re ? mpcData.re.toFixed(3) : '—'}</td>
                </tr>
              </tbody>
            </table>
            
            <p className="mt-4" style={{ fontSize: '1.1rem', fontStyle: 'italic', color: 'var(--accent-color)' }}>
              "LambdaX trades stricter SLA guarantees for substantially lower infrastructure consumption."
            </p>
          </div>
        </div>
      </div>
    </div>
  );
};

export default Experiments;
