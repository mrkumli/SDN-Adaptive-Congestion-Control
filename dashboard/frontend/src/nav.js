import { LayoutDashboard, Network, Terminal, Gauge, Activity, Workflow, Share2, LineChart } from 'lucide-react'

// Two sections: the final project (Parts 2–3 fabric) first, Part 1 kept separately as the baseline.
export const SECTIONS = [
  {
    title: 'Fabric · Parts 2–3',
    items: [
      { to: '/', label: 'Fabric Overview', Icon: Workflow },
      { to: '/fabric/topology', label: 'Leaf-Spine Topology', Icon: Share2 },
      { to: '/fabric/results', label: 'Fabric Results', Icon: LineChart },
    ],
  },
  {
    title: 'Part 1 · Baseline',
    items: [
      { to: '/part1', label: 'Overview', Icon: LayoutDashboard },
      { to: '/part1/topology', label: 'Network Topology', Icon: Network },
      { to: '/part1/task1', label: 'Task 1 · Infrastructure', Icon: Terminal },
      { to: '/part1/task2', label: 'Task 2 · Congestion Control', Icon: Gauge },
      { to: '/part1/results', label: 'Experiments & Results', Icon: Activity },
    ],
  },
]
export const NAV = SECTIONS.flatMap((s) => s.items)
