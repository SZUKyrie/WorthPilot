import React from 'react';
import ReactDOM from 'react-dom/client';
import { ConfigProvider } from 'antd';
import enUS from 'antd/locale/en_US';
import App from './App';
import './style.css';

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ConfigProvider locale={enUS} theme={{ token: {
      colorPrimary: '#236b59', borderRadius: 9, colorText: '#1d3430',
      colorBgLayout: '#f5f6f3', fontFamily: 'Inter, -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif',
    } }}>
      <App />
    </ConfigProvider>
  </React.StrictMode>,
);
