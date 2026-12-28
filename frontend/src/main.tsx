import React from 'react';
import ReactDOM from 'react-dom/client';
import { ConfigProvider } from 'antd';
import enUS from 'antd/locale/en_US';
import App from './App';
import './style.css';

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ConfigProvider
      locale={enUS}
      theme={{
        token: {
          colorPrimary: '#c2410c',
          colorInfo: '#2c4a63',
          colorSuccess: '#3d7a4a',
          colorWarning: '#a86416',
          colorError: '#b42318',
          colorText: '#1c1c1c',
          colorTextSecondary: '#625c51',
          colorBorder: '#d9cfbb',
          colorBorderSecondary: '#e7decd',
          colorBgLayout: '#f4efe4',
          colorBgContainer: '#fffdf7',
          colorBgElevated: '#fffdf7',
          borderRadius: 4,
          fontFamily: 'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif',
          boxShadowSecondary: '0 8px 28px rgba(20, 26, 33, 0.12)',
        },
        components: {
          Button: { primaryShadow: 'none', defaultShadow: 'none', fontWeight: 500 },
          Card: { headerFontSize: 16 },
          Table: { headerBg: '#efe7d7', headerColor: '#3a342a' },
          Modal: { contentBg: '#fffdf7', headerBg: '#fffdf7' },
        },
      }}
    >
      <App />
    </ConfigProvider>
  </React.StrictMode>,
);
