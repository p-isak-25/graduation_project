import React, { useState, useEffect, useMemo, useCallback, useRef } from 'react';
import { BrowserRouter as Router, Routes, Route, useNavigate, useParams } from "react-router-dom";
import { getSymbols, getPrices, getAnomalies, getNews, getDashboardSummary, getLatencyStats, getSocket, subscribeSymbol, unsubscribeSymbol } from './api';
import Chart from "./components/Chart";
import News from "./components/News";
import './App.css'

/**
 * 이상 탐지 클러스터링 로직 (Gap + 방향성 기반 연속 클러스터링)
 */
const getClusteredAnomalies = (anomalies, gapMinutes = 15) => {
    if (!anomalies || anomalies.length === 0) return [];

    const sorted = [...anomalies].sort((a, b) => new Date(a.event_time) - new Date(b.event_time));
    const clusters = [];
    let currentCluster = [sorted[0]];

    for (let i = 1; i < sorted.length; i++) {
        const prev = currentCluster[currentCluster.length - 1];
        const gap = (new Date(sorted[i].event_time) - new Date(prev.event_time)) / 60000;
        const sameDirection = ((sorted[i].change_percent || 0) >= 0) === ((prev.change_percent || 0) >= 0);

        if (gap <= gapMinutes && sameDirection) {
            currentCluster.push(sorted[i]);
        } else {
            clusters.push(currentCluster);
            currentCluster = [sorted[i]];
        }
    }
    clusters.push(currentCluster);

    return clusters.map(cluster => {
        const rep = cluster.reduce((max, curr) => (curr.score > max.score ? curr : max), cluster[0]);
        return {
            representative: rep,
            members: cluster,
            startTime: cluster[0].event_time,
            endTime: cluster[cluster.length - 1].event_time
        };
    });
};

const HISTORY_PAGE_SIZE = 2000;
const ANOMALY_PAGE_SIZE = 1000;

const mergeByKey = (current, incoming, getKey) => {
    const merged = new Map();
    [...current, ...incoming].forEach(item => merged.set(getKey(item), item));
    return Array.from(merged.values());
};

const mergePrices = (current, incoming) => mergeByKey(current, incoming, item => item.timestamp)
    .sort((a, b) => new Date(a.timestamp) - new Date(b.timestamp));

const mergeAnomalies = (current, incoming) => mergeByKey(current, incoming, item => item.anomaly_id);
const mergeNews = (current, incoming) => mergeByKey(current, incoming, item => item.news_id);

function HomeDashboard({ chartHeight, contentWidth }) {
    const [searchTicker, setSearchTicker] = useState("");
    const [showSuggestions, setShowSuggestions] = useState(false);
    const [symbols, setSymbols] = useState([]);
    const [summary, setSummary] = useState([]);
    const [recentAnomalies, setRecentAnomalies] = useState([]);
    const [latencyStats, setLatencyStats] = useState(null);
    const [showLatencyModal, setShowLatencyModal] = useState(false);
    const navigate = useNavigate();

    // ESC 키로 모달 닫기
    useEffect(() => {
        const handleKeyDown = (e) => {
            if (e.key === 'Escape') setShowLatencyModal(false);
        };
        if (showLatencyModal) {
            window.addEventListener('keydown', handleKeyDown);
        }
        return () => window.removeEventListener('keydown', handleKeyDown);
    }, [showLatencyModal]);

    // DB에서 심볼 목록 + 대시보드 요약 로드
    useEffect(() => {
        getSymbols().then(setSymbols).catch(() => { });
        getDashboardSummary().then(data => {
            setSummary(data.symbols);
            setRecentAnomalies(data.recentAnomalies);
        }).catch(() => { });
        getLatencyStats().then(setLatencyStats).catch(() => { });

        // Socket.IO 실시간 이상 탐지 수신
        const socket = getSocket();
        const handleAnomaly = (data) => {
            setRecentAnomalies(prev => [data, ...prev].slice(0, 20));
        };
        socket.on('anomaly:detected', handleAnomaly);

        // 주기적 갱신 (30초)
        const interval = setInterval(() => {
            getDashboardSummary().then(data => {
                setSummary(data.symbols);
                setRecentAnomalies(data.recentAnomalies);
            }).catch(() => { });
        }, 30000);

        return () => {
            socket.off('anomaly:detected', handleAnomaly);
            clearInterval(interval);
        };
    }, []);

    // 심볼 목록 기반 자동완성 (기존 하드코딩 대체)
    const filteredTickers = symbols
        .filter(ticker => ticker.toLowerCase().includes(searchTicker.toLowerCase()))
        .sort((a, b) => a.localeCompare(b));

    const handleSearch = (e) => {
        e.preventDefault();
        const target = searchTicker.trim();
        if (target) {
            // 자동완성 목록이 있으면 첫 번째 항목을 사용, 없으면 입력값 사용
            const finalTicker = filteredTickers.length > 0 ? filteredTickers[0] : target;
            navigate(`/${finalTicker.toUpperCase()}`);
        }
    };

    // 요약 통계 계산
    const totalAnomalies = summary.reduce((acc, s) => acc + (s.anomaly_count || 0), 0);
    const totalNews = summary.reduce((acc, s) => acc + (s.news_count || 0), 0);

    return (
        <div id="dashboard" style={{ height: chartHeight, width: contentWidth }}>
            <div className="dashboard-top">
                <form className="search-bar" onSubmit={handleSearch}>
                    <div className="search-input-wrapper">
                        <div className="input-with-autocomplete">
                            <input
                                type="text"
                                placeholder="심볼 검색 (예: MOCK)"
                                value={searchTicker}
                                onChange={(e) => {
                                    setSearchTicker(e.target.value);
                                    setShowSuggestions(true);
                                }}
                                onFocus={() => setShowSuggestions(true)}
                                onBlur={() => setTimeout(() => setShowSuggestions(false), 200)}
                            />
                            {showSuggestions && filteredTickers.length > 0 && (
                                <ul className="autocomplete-list">
                                    {filteredTickers.map(ticker => (
                                        <li
                                            key={ticker}
                                            onMouseDown={(e) => {
                                                e.preventDefault();
                                                setSearchTicker(ticker);
                                                navigate(`/${ticker}`);
                                            }}
                                        >
                                            {ticker}
                                        </li>
                                    ))}
                                </ul>
                            )}
                        </div>
                        <button type="submit">검색</button>
                    </div>
                </form>
                <div className="stats-container">
                    <div className="stat-box">
                        <h3>활성 심볼</h3>
                        <p className="stat-value">{summary.length}</p>
                    </div>
                    <div className="stat-box">
                        <h3>이상 탐지</h3>
                        <p className="stat-value">{totalAnomalies}</p>
                    </div>
                    <div className="stat-box">
                        <h3>분석된 뉴스</h3>
                        <p className="stat-value">{totalNews}</p>
                    </div>
                    <button
                        type="button"
                        className="stat-box stat-box-btn"
                        onClick={() => setShowLatencyModal(true)}
                        title="클릭하여 상세 분석 완료 시간 보기"
                    >
                        <div className="stat-box-btn-header">
                            <h3>평균 분석 완료 시간</h3>
                            <span className="stat-box-btn-badge">상세 ↗</span>
                        </div>
                        <p className="stat-value">
                            {latencyStats?.avg_total_latency ? `${latencyStats.avg_total_latency.toFixed(4)}s` : '—'}
                        </p>
                    </button>
                </div>
            </div>

            <div className="dashboard-bottom">
                <div className="anomaly-list">
                    <h2>최근 발견된 이상치</h2>
                    {recentAnomalies.length === 0 ? (
                        <div style={{ color: '#555', padding: '20px', textAlign: 'center' }}>
                            실시간 이상 탐지 대기 중…
                        </div>
                    ) : (
                        <ul>
                            {recentAnomalies.map((a, idx) => (
                                <li key={a.anomaly_id || idx}>
                                    <span className="anomaly-ticker" onClick={() => navigate(`/${a.symbol}`)}>{a.symbol}</span>
                                    <span className="anomaly-desc">{a.message}</span>
                                    <span className="anomaly-time">
                                        {a.detected_at ? new Date(a.detected_at).toLocaleTimeString() : ''}
                                    </span>
                                </li>
                            ))}
                        </ul>
                    )}
                </div>
                <div className="bottom-right-container">
                    <div className="empty-panel"></div>
                    <div className="empty-panel"></div>
                </div>
            </div>

            {/* 레이턴시 상세 모달 */}
            {showLatencyModal && (
                <div className="modal-overlay" onClick={() => setShowLatencyModal(false)}>
                    <div className="modal-content latency-modal" onClick={(e) => e.stopPropagation()}>
                        <div className="modal-header">
                            <h2>평균 분석 완료 시간 상세</h2>
                            <button
                                type="button"
                                className="modal-close-btn"
                                onClick={() => setShowLatencyModal(false)}
                                title="닫기"
                            >
                                ✕
                            </button>
                        </div>
                        <div className="modal-body">
                            {latencyStats ? (
                                <>
                                    <table className="latency-table modal-latency-table">
                                        <thead>
                                            <tr>
                                                <th>단계</th>
                                                <th>Min</th>
                                                <th>Max</th>
                                                <th>Avg</th>
                                            </tr>
                                        </thead>
                                        <tbody>
                                            <tr>
                                                <td>Summary</td>
                                                <td>{latencyStats.min_summary_latency?.toFixed(4) ?? '—'}s</td>
                                                <td>{latencyStats.max_summary_latency?.toFixed(4) ?? '—'}s</td>
                                                <td>{latencyStats.avg_summary_latency?.toFixed(4) ?? '—'}s</td>
                                            </tr>
                                            <tr>
                                                <td>NLI</td>
                                                <td>{latencyStats.min_nli_latency?.toFixed(4) ?? '—'}s</td>
                                                <td>{latencyStats.max_nli_latency?.toFixed(4) ?? '—'}s</td>
                                                <td>{latencyStats.avg_nli_latency?.toFixed(4) ?? '—'}s</td>
                                            </tr>
                                            <tr>
                                                <td>ABSA</td>
                                                <td>{latencyStats.min_absa_latency?.toFixed(4) ?? '—'}s</td>
                                                <td>{latencyStats.max_absa_latency?.toFixed(4) ?? '—'}s</td>
                                                <td>{latencyStats.avg_absa_latency?.toFixed(4) ?? '—'}s</td>
                                            </tr>
                                            <tr className="latency-total-row">
                                                <td>Total</td>
                                                <td>{latencyStats.min_total_latency?.toFixed(4) ?? '—'}s</td>
                                                <td>{latencyStats.max_total_latency?.toFixed(4) ?? '—'}s</td>
                                                <td>{latencyStats.avg_total_latency?.toFixed(4) ?? '—'}s</td>
                                            </tr>
                                        </tbody>
                                    </table>
                                    <p className="latency-count">측정 대상: {latencyStats.total_news_calculated?.toLocaleString() ?? 0}건</p>
                                </>
                            ) : (
                                <div style={{ color: '#888', padding: '30px', textAlign: 'center' }}>
                                    레이턴시 데이터 로딩 중…
                                </div>
                            )}
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
}

const TICKER_TO_NAME = {
    "MOCK": "Google",
    "NVDA": "Nvidia",
    "AAPL": "Apple",
    "MSFT": "Microsoft",
    "AMZN": "Amazon",
    "GOOGL": "Google",
    "AVGO": "Broadcom",
    "META": "Meta",
    "TSLA": "Tesla",
    "BRK-B": "Berkshire Hathaway",
    "WMT": "Walmart",
    "LLY": "Eli Lilly",
    "JPM": "JPMorgan Chase",
    "XOM": "ExxonMobil",
    "JNJ": "Johnson & Johnson",
    "V": "Visa",
    "COST": "Costco",
    "MA": "Mastercard",
    "ORCL": "Oracle",
    "MU": "Micron Technology",
    "BTC-USD": "Bitcoin"
};

////////////////////////////////////////
// Symbol Detail Page (/:ticker 라우트) //
////////////////////////////////////////
function SymbolDetail({ chartHeight, chartWidth, newsHeight, newsWidth }) {
    const { ticker } = useParams();
    const symbol = ticker?.toUpperCase() || '';
    const companyName = TICKER_TO_NAME[symbol] || '';

    const [prices, setPrices] = useState([]);
    const [anomalies, setAnomalies] = useState([]);
    const [newsItems, setNewsItems] = useState([]);
    const [liveProgress, setLiveProgress] = useState([]);
    const [selectedCluster, setSelectedCluster] = useState(null);
    const oldestPriceTimestampRef = useRef(null);
    const isLoadingHistoryRef = useRef(false);
    const hasMoreHistoryRef = useRef(true);
    const historyRequestVersionRef = useRef(0);

    // 이상치 클러스터링 계산 (메모이제이션)
    const clusteredAnomalies = useMemo(() => getClusteredAnomalies(anomalies), [anomalies]);

    const loadOlderHistory = useCallback(async () => {
        const before = oldestPriceTimestampRef.current;
        if (!symbol || !before || isLoadingHistoryRef.current || !hasMoreHistoryRef.current) return;

        const requestVersion = historyRequestVersionRef.current;
        isLoadingHistoryRef.current = true;

        try {
            const [olderPrices, olderAnomalies, olderNews] = await Promise.all([
                getPrices(symbol, HISTORY_PAGE_SIZE, null, before),
                getAnomalies(symbol, ANOMALY_PAGE_SIZE, before),
                getNews(symbol, 50, before),
            ]);

            if (requestVersion !== historyRequestVersionRef.current) return;

            if (olderPrices.length === 0) {
                hasMoreHistoryRef.current = false;
                return;
            }

            oldestPriceTimestampRef.current = olderPrices[0].timestamp;
            setPrices(prev => mergePrices(prev, olderPrices));
            setAnomalies(prev => mergeAnomalies(prev, olderAnomalies));
            setNewsItems(prev => mergeNews(prev, olderNews));

            if (olderPrices.length < HISTORY_PAGE_SIZE) {
                hasMoreHistoryRef.current = false;
            }
        } catch (error) {
            console.error(error);
        } finally {
            if (requestVersion === historyRequestVersionRef.current) {
                isLoadingHistoryRef.current = false;
            }
        }
    }, [symbol]);

    // DB 히스토리 로드
    useEffect(() => {
        if (!symbol) return;
        const requestVersion = ++historyRequestVersionRef.current;
        oldestPriceTimestampRef.current = null;
        isLoadingHistoryRef.current = false;
        hasMoreHistoryRef.current = true;
        setPrices([]);
        setAnomalies([]);
        setNewsItems([]);
        setLiveProgress([]);
        setSelectedCluster(null);
        Promise.all([
            getPrices(symbol, HISTORY_PAGE_SIZE),
            getAnomalies(symbol, ANOMALY_PAGE_SIZE),
            getNews(symbol),
        ]).then(([p, a, n]) => {
            if (requestVersion !== historyRequestVersionRef.current) return;
            oldestPriceTimestampRef.current = p[0]?.timestamp || null;
            hasMoreHistoryRef.current = p.length === HISTORY_PAGE_SIZE;
            setPrices(p);
            setAnomalies(a);
            setNewsItems(n);
        }).catch(console.error);
    }, [symbol]);

    // Socket.IO 실시간 구독
    useEffect(() => {
        if (!symbol) return;
        const socket = getSocket();
        subscribeSymbol(symbol);

        const handleTick = (data) => {
            if (data.symbol !== symbol) return;
            setPrices(prev => [...prev, {
                timestamp: data.timestamp,
                price: data.price,
                change_percent: data.change_percent,
            }]);
        };

        const handleAnomaly = (data) => {
            if (data.symbol !== symbol) return;
            setAnomalies(prev => [data, ...prev]);
        };

        const handleProgress = (data) => {
            if (data.symbol !== symbol) return;
            setLiveProgress(prev => {
                const idx = prev.findIndex(p => p.news_id === data.news_id);
                if (idx >= 0) { const u = [...prev]; u[idx] = data; return u; }
                return [data, ...prev];
            });
        };

        const handleFinal = (data) => {
            if (data.symbol !== symbol) return;
            setLiveProgress(prev => prev.filter(p => p.news_id !== data.news_id));
            setNewsItems(prev => {
                const idx = prev.findIndex(n => n.news_id === data.news_id);
                if (idx >= 0) { const u = [...prev]; u[idx] = data; return u; }
                return [data, ...prev];
            });
        };

        const handleClear = (data) => {
            if (data.symbol !== symbol) return;
            // 상태 초기화 (함수형 업데이트 사용으로 레이스 컨디션 방지)
            setPrices(() => []);
            setAnomalies(() => []);
            setNewsItems(() => []);
            setLiveProgress(() => []);
            setSelectedCluster(null);
        };

        socket.on('price:tick', handleTick);
        socket.on('anomaly:detected', handleAnomaly);
        socket.on('news:progress', handleProgress);
        socket.on('news:final', handleFinal);
        socket.on('symbol:clear', handleClear);

        return () => {
            unsubscribeSymbol(symbol);
            socket.off('price:tick', handleTick);
            socket.off('anomaly:detected', handleAnomaly);
            socket.off('news:progress', handleProgress);
            socket.off('news:final', handleFinal);
            socket.off('symbol:clear', handleClear);
        };
    }, [symbol]);

    return (
        <>
            <div id='chart' style={{ height: chartHeight + 20 }}>
                <div id='chart-symbol-label'>
                    <span id='chart-symbol-ticker'>{symbol}</span>
                    {companyName && <span id='chart-symbol-name'>{companyName}</span>}
                </div>
                <Chart
                    prices={prices}
                    clusteredAnomalies={clusteredAnomalies}
                    selectedCluster={selectedCluster}
                    setSelectedCluster={setSelectedCluster}
                    symbol={symbol}
                    chartHeight={chartHeight - 32}
                    chartWidth={chartWidth}
                    newsItems={newsItems}
                    onLoadMore={loadOlderHistory}
                />
            </div>
            <div id='news' style={{ height: newsHeight + 20 }}>
                <News
                    newsItems={newsItems}
                    liveProgress={liveProgress}
                    selectedCluster={selectedCluster}
                    setSelectedCluster={setSelectedCluster}
                    anomalies={anomalies}
                    newsHeight={newsHeight}
                    newsWidth={newsWidth}
                />
            </div>
        </>
    );
}

export default function App() {

    //////////////////////////////////////////
    // 반응형 디자인을 위한 콘텐츠 크기 계산 //
    //////////////////////////////////////////
    const [contentWidth, setContentWidth] = useState(window.innerWidth * 0.90); // content-wrapper width : 90%
    const [chartHeight, setChartHeight] = useState(window.innerHeight - 80 - 90 - 40); // chart height : 전체 - 헤더 크기 (마진 30 * 2 + 높이 80) - 밑에 가져야 할 마진 30 - 가져야 할 패딩 10 * 2
    const [chartWidth, setChartWidth] = useState(window.innerWidth * 0.6);
    const [newsHeight, setNewsHeight] = useState(window.innerHeight - 80 - 90 - 40);
    const [newsWidth, setNewsWidth] = useState(window.innerWidth * 0.3 - 30 - 40);
    const [dashboardHeight, setDashboardHeight] = useState(window.innerHeight - 80 - 90 - 20);

    useEffect(
        () => {
            const handleResize = () => {
                const HEADER_OFFSET = 170; // 80(header) + 30(margin-top) + 30(margin-bottom) + 30(content-bottom)
                const PADDING_OFFSET = 20; // 10px padding * 2 (top/bottom)

                if (window.innerWidth <= 767) { // 모바일 화면 대응
                    setContentWidth(window.innerWidth * 0.9)
                    const mobileBaseHeight = (window.innerHeight - 150 - 40) / 2;
                    setChartHeight(mobileBaseHeight - PADDING_OFFSET);
                    setChartWidth(window.innerWidth * 0.9 - 20);
                    setNewsHeight(mobileBaseHeight - PADDING_OFFSET);
                    setNewsWidth(window.innerWidth * 0.9 - 20);
                    setDashboardHeight(window.innerHeight - 150);
                } else { // 데스크톱 화면 대응
                    const baseHeight = window.innerHeight - HEADER_OFFSET;
                    setContentWidth(window.innerWidth * 0.9)
                    setChartHeight(baseHeight - PADDING_OFFSET);
                    setChartWidth(window.innerWidth * 0.60);
                    setNewsHeight(baseHeight - PADDING_OFFSET);
                    setNewsWidth(window.innerWidth * 0.3 - 30 - 40);
                    setDashboardHeight(baseHeight);
                }
            };
            handleResize();
            window.addEventListener('resize', handleResize);
            return () => {
                window.removeEventListener('resize', handleResize);
            };
        }, []
    );

    return (
        <Router>
            <header>
                <div id="logo-wrapper" onClick={() => window.location.href = '/'} style={{ cursor: 'pointer' }}>
                    <img id='logo' src="./logo.png" width={70} />
                </div>
                <div id='title-wrapper'>
                    <p id="title" onClick={() => window.location.href = '/'} style={{ cursor: 'pointer' }}>Epoch Pulse<span id="dot">.</span></p>
                    <button id="github-button" onClick={(e) => { e.stopPropagation(); window.open("https://github.com/0w0i0n0g0") }}><img src="https://cdn.pixabay.com/photo/2022/01/30/13/33/github-6980894_1280.png" /></button>
                </div>
            </header>
            <div id="content-wrapper" style={{ width: contentWidth }}>
                <Routes>
                    <Route path="/" element={<HomeDashboard chartHeight={dashboardHeight} contentWidth={contentWidth} />} />
                    <Route path="/:ticker" element={
                        <SymbolDetail chartHeight={chartHeight} chartWidth={chartWidth} newsHeight={newsHeight} newsWidth={newsWidth} />
                    } />
                </Routes>
            </div>
        </Router>
    );
}
