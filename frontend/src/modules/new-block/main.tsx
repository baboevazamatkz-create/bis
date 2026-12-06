import React from 'react';
import ReactDOM from 'react-dom/client';
import NewBlockWorkspace from './NewBlockWorkspace';
import '../../styles.css';
import '../../shell.css';
import './workspace.css';

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode><NewBlockWorkspace /></React.StrictMode>,
);
