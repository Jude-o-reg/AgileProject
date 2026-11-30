import freshersFair from '../assets/freshers-fair.jpg';
import boardGameNight from '../assets/board-game-night.jpg';
import codingWorkshop from '../assets/coding-workshop.jpg';
import sportsDay from '../assets/sports-day.jpg';
import careersFair from '../assets/careers-fair.jpg';
import studyGroup from '../assets/study-group.jpg';
import movieNight from '../assets/movie-night.jpg';

export const events = [
    {
        id: 'freshers-fair',
        title: "Fresher's Fair",
        image: freshersFair,
        shortDescription: 'Meet every society and club on campus in one afternoon.',
        description:
            'Browse stalls from over 80 societies, grab free merch, and sign up for the ones that interest you. Great for new students and returning ones looking to try something new.',
        location: 'Main Hall',
        date: '2026-11-12',
        time: '12:00 - 16:00',
    },
    {
        id: 'board-game-night',
        title: 'Board Game Night',
        image: boardGameNight,
        shortDescription: 'Casual games, snacks, and a good way to meet people.',
        description: 'Bring a game or borrow one of ours. No experience needed.',
        location: 'Student Hub, Room 2',
        date: '2026-11-14',
        time: '18:30 - 21:00',
    },
    {
        id: 'coding-workshop',
        title: 'Beginner Coding Workshop',
        image: codingWorkshop,
        shortDescription: 'Learn the basics of programming in a friendly, hands-on workshop.',
        description: 'Join fellow students for an introduction to programming. Work through simple coding challenges, learn useful development skills and get help from experienced students. Suitable for beginners.',
        location: 'Computer Lab 1',
        date: '2026-11-16',
        time: '14:00 - 16:00',
    },
    {
        id: 'campus-sports-day',
        title: 'Campus Sports Day',
        image: sportsDay,
        shortDescription: 'Get active, meet new people and take part in campus sports.',
        description: 'Take part in a range of fun sporting activities, including football, basketball and relay races. Whether you are competitive or just looking to have fun, everyone is welcome.',
        location: 'MTU Sports Grounds',
        date: '2026-11-18',
        time: '11:00 - 15:00',
    },
    {
        id: 'careers-fair',
        title: 'Student Careers Fair',
        image: careersFair,
        shortDescription: 'Meet employers and discover internship and graduate opportunities.',
        description: 'Connect with companies from a variety of industries, learn about available placements and graduate programmes, and get advice on CV writing and interview preparation.',
        location: 'MTU Main Building',
        date: '2026-11-20',
        time: '10:00 - 14:00',
    },
    {
        id: 'study-group',
        title: 'Group Study Session',
        image: studyGroup,
        shortDescription: 'Prepare for upcoming exams alongside other students.',
        description: 'Bring your notes, assignments and questions to a collaborative study session. Meet students from different courses, share knowledge and work together in a relaxed environment.',
        location: 'Library, Study Room 3',
        date: '2026-11-23',
        time: '13:00 - 16:00',
    },
    {
        id: 'movie-night',
        title: 'Student Movie Night',
        image: movieNight,
        shortDescription: 'Relax with a movie, snacks and fellow students.',
        description: 'Take a break from college work and enjoy a movie night with other students. Snacks and refreshments will be available. Everyone is welcome to attend.',
        location: 'Student Hub, Main Lounge',
        date: '2026-11-25',
        time: '19:00 - 21:30',
    },

];