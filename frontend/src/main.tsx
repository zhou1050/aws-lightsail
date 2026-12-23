import React from 'react'
import ReactDOM from 'react-dom/client'
import { ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import App from './App'
import { AuthProvider } from './auth/AuthContext'
import './index.css'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ConfigProvider
      locale={zhCN}
      theme={{
        token: {
          colorPrimary: '#2f6fed',
          borderRadius: 5,
          fontSize: 13,
          fontSizeHeading3: 18,
          controlHeight: 28,
          controlHeightSM: 24,
          controlHeightLG: 34,
          padding: 12,
          paddingSM: 8,
          margin: 12,
          marginSM: 8,
          colorBgLayout: '#f3f5f8',
        },
        components: {
          Table: {
            cellPaddingBlock: 5, cellPaddingBlockMD: 4, cellPaddingBlockSM: 4,
            cellPaddingInline: 9, cellPaddingInlineMD: 8, cellPaddingInlineSM: 7,
            cellFontSize: 13, cellFontSizeMD: 13, cellFontSizeSM: 13,
            headerBg: '#f5f7fa',
          },
          Card: {
            bodyPadding: 12, bodyPaddingSM: 8, headerHeight: 38, headerHeightSM: 32,
            headerFontSize: 14, headerFontSizeSM: 13,
          },
          Form: { itemMarginBottom: 12, verticalLabelPadding: '0 0 4px' },
          Button: { paddingInline: 10, paddingInlineSM: 6 },
          Select: { optionHeight: 28, optionPadding: '4px 10px' },
          Layout: {
            headerHeight: 44,
            siderBg: '#10182b',
            headerBg: '#ffffff',
          },
          Menu: {
            itemHeight: 31,
            itemMarginBlock: 2,
            itemBorderRadius: 4,
            groupTitleFontSize: 12,
            darkItemBg: '#10182b',
            darkItemSelectedBg: '#1f2b47',
          },
        },
      }}
    >
      <AuthProvider>
        <App />
      </AuthProvider>
    </ConfigProvider>
  </React.StrictMode>,
)
