import { Routes, Route, Navigate } from 'react-router-dom'
import Layout from './components/Layout.jsx'
import FabricOverview from './pages/FabricOverview.jsx'
import FabricTopology from './pages/FabricTopology.jsx'
import FabricResults from './pages/FabricResults.jsx'
import Overview from './pages/Overview.jsx'
import Topology from './pages/Topology.jsx'
import Task1 from './pages/Task1.jsx'
import Task2 from './pages/Task2.jsx'
import Results from './pages/Results.jsx'

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<FabricOverview />} />
        <Route path="/fabric/topology" element={<FabricTopology />} />
        <Route path="/fabric/results" element={<FabricResults />} />
        <Route path="/part1" element={<Overview />} />
        <Route path="/part1/topology" element={<Topology />} />
        <Route path="/part1/task1" element={<Task1 />} />
        <Route path="/part1/task2" element={<Task2 />} />
        <Route path="/part1/results" element={<Results />} />
        {/* old Part 1 addresses */}
        {['topology', 'task1', 'task2', 'results'].map((p) => <Route key={p} path={`/${p}`} element={<Navigate to={`/part1/${p}`} replace />} />)}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  )
}
