import MicrocontrollerCard from '../components/MicrocontrollerCard';

export default function MicrocontrollerPage() {
    return (
        <main className="mx-auto max-w-5xl p-6">
            <h1 className="text-3xl font-bold">Room Conditions</h1>
            <p className="mt-2 text-gray-600">
                Live noise and air quality readings from popular study spaces.
            </p>

            <div className="mt-6 grid grid-cols-1 gap-6 md:grid-cols-2">
                <MicrocontrollerCard name="Microcontroller 1" location="Library" noise={60} airQuality={30} />
                <MicrocontrollerCard name="Microcontroller 2" location="Le Cheile" noise={null} airQuality={null} />
            </div>
        </main>
    );
}