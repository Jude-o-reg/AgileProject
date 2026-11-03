import { Routes, Route } from 'react-router-dom';
import MicroCont from './pages/MicrocontrollerPage.jsx';
import MapPage from "./components/Map.jsx";
import LayoutHome from "./components/LayoutHome.jsx";
import EventPage from "./pages/EventsPage.jsx";
import LayoutHub from "./components/LayoutHub.jsx";
import EventDetails from "./pages/EventDetails.jsx";
import MicrocontrollerPage from "./pages/MicrocontrollerPage.jsx";
import HomePage from "./pages/Home.jsx";
function App() {
    return (
        <Routes>
            <Route element={<LayoutHome />}>
                <Route path="/" element={<HomePage />} />
            </Route>
            <Route element={<LayoutHub />}>
                <Route path="/Data-reading" element={<MicrocontrollerPage />} />
                <Route path="/Map" element={<MapPage />} />
                <Route path="/EventsPage" element={<EventPage />} />
                <Route path="/EventDetails" element={<EventDetails />} />

            </Route>
        </Routes>
    );
}

export default App;