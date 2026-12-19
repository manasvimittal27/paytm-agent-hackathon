import React from 'react'
import { createRoot } from 'react-dom/client'
import App from './App.jsx'
import Suraksha from './Suraksha.jsx'
import './styles.css'

// #suraksha opens the customer-wallet feature (Suraksha Gullak); everything else is the merchant buddy.
const Root = window.location.hash === '#suraksha' ? Suraksha : App
createRoot(document.getElementById('root')).render(<Root />)
