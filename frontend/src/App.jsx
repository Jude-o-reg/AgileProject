import { Routes, Route } from 'react-router-dom';
import Home from './pages/Home.jsx';
import MicrocontrollerPage from './pages/MicrocontrollerPage.jsx';
import MapPage from './pages/MapPage.jsx';
import EventsPage from './pages/EventsPage.jsx';
import EventDetails from './pages/EventDetails.jsx';
import LayoutHome from './components/LayoutHome.jsx';
import LayoutHub from './components/LayoutHub.jsx';

function App() {
    return (
        <Routes>
            <Route element={<LayoutHome />}>
                <Route path="/" element={<Home />} />
            </Route>

            <Route element={<LayoutHub />}>
                <Route path="/data" element={<MicrocontrollerPage />} />
                <Route path="/map" element={<MapPage />} />
                <Route path="/events" element={<EventsPage />} />
                <Route path="/events/:id" element={<EventDetails />} />
            </Route>
        </Routes>
    );
}

export default App;