import React from 'react';

/**
 * 뉴스 분석 결과 시각화 컴포넌트
 * 
 * 원본 구조 유지, 데이터 소스만 변경:
 * - newsItems: DB에서 가져온 terminal state (DONE, DROPPED) 뉴스
 * - liveProgress: Socket.IO로 실시간 수신 중인 진행 상태 뉴스
 */
export function News({ newsItems, liveProgress, selectedCluster, setSelectedCluster, anomalies, newsWidth, newsHeight }) {
    
    // 상태별 배지 클래스 결정
    const getStatusClass = (status) => {
        const s = (status || "").toLowerCase();
        if (s.includes("collected")) return "status-collected";
        if (s.includes("summarized")) return "status-summarized";
        if (s.includes("nli_passed")) return "status-nli_passed";
        if (s.includes("nli_dropped") || s === "dropped") return "status-nli_dropped";
        if (s.includes("done")) return "status-done";
        return "";
    };

    // 감성 결과 아이콘 및 클래스 결정
    const getSentimentConfig = (label) => {
        const l = (label || "").toLowerCase();
        if (l === "positive") return { icon: "📈", class: "sentiment-positive", text: "Positive" };
        if (l === "negative") return { icon: "📉", class: "sentiment-negative", text: "Negative" };
        return { icon: "➖", class: "sentiment-neutral", text: "Neutral" };
    };

    // 영향도(Impact) 점수에 따른 단일 그라데이션 색상 계산 (0.0: 실버그레이 -> 0.5: 골드옐로우 -> 1.0: 코랄/선셋레드)
    const getImpactColor = (score) => {
        const s = Math.max(0, Math.min(1, score || 0));
        let r, g, b;
        if (s <= 0.5) {
            const t = s / 0.5;
            r = Math.round(156 + (255 - 156) * t);
            g = Math.round(163 + (215 - 163) * t);
            b = Math.round(175 + (0 - 175) * t);
        } else {
            const t = (s - 0.5) / 0.5;
            r = Math.round(255 + (255 - 255) * t);
            g = Math.round(215 + (77 - 215) * t);
            b = Math.round(0 + (79 - 0) * t);
        }
        return `rgb(${r}, ${g}, ${b})`;
    };

    // 선택된 클러스터의 날짜 및 시간 포맷팅
    const formatClusterTime = (cluster) => {
        if (!cluster) return '';
        const startDate = new Date(cluster.startTime || cluster.representative?.event_time);
        if (isNaN(startDate.getTime())) return '';

        const endDate = cluster.endTime ? new Date(cluster.endTime) : null;
        const hasDifferentEnd = endDate && !isNaN(endDate.getTime()) && startDate.getTime() !== endDate.getTime();

        const dateStr = startDate.toLocaleDateString();
        const startTimeStr = startDate.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

        if (!hasDifferentEnd) {
            return `${dateStr} ${startTimeStr}`;
        }

        const isSameDate = startDate.toDateString() === endDate.toDateString();
        const endTimeStr = endDate.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

        if (isSameDate) {
            return `${dateStr} ${startTimeStr} ~ ${endTimeStr}`;
        }

        return `${dateStr} ${startTimeStr} ~ ${endDate.toLocaleDateString()} ${endTimeStr}`;
    };

    // 실시간 진행 중인 뉴스 + DB 완료된 뉴스 합치기 및 종합 점수 계산
    const allItemsRaw = React.useMemo(() => [
        ...(liveProgress || []).map(item => ({ ...item, _live: true })),
        ...(newsItems || []).filter(dbItem =>
            !(liveProgress || []).some(lp => lp.news_id === dbItem.news_id)
        ),
    ], [liveProgress, newsItems]);

    const anomalyById = React.useMemo(() => {
        return new Map((anomalies || []).map(anomaly => [anomaly.anomaly_id, anomaly]));
    }, [anomalies]);

    // 선택된 클러스터 기반 필터링
    const filteredItems = React.useMemo(() => {
        if (!selectedCluster) return allItemsRaw;
        
        const start = new Date(selectedCluster.startTime).getTime() - 20 * 60 * 1000;
        const end = new Date(selectedCluster.endTime).getTime() + 20 * 60 * 1000;
        
        return allItemsRaw.filter(item => {
            const ts = new Date(item.metadata?.timestamp || item.published_at).getTime();
            return ts >= start && ts <= end;
        });
    }, [allItemsRaw, selectedCluster]);

    const allItems = filteredItems.map(item => {
        const nli = item.nli_result || {};
        const absa = item.absa_result || {};
        
        // 1. Entailment 점수 추출 (명시적으로 entailment 점수만 사용)
        let entailmentScore = 0;
        if (nli.all_scores) {
            entailmentScore = nli.all_scores.entailment || nli.all_scores.Entailment || 0;
        } else if (nli.label && nli.label.toLowerCase() === 'entailment') {
            entailmentScore = nli.score || 0;
        }

        // 2. Sentiment 점수 추출 (감성 강도)
        const sentimentScore = absa.score || 0;

        // 3. 방향성 일치 가중치 (Alignment Weight) 계산
        // 승인된 기준: 일치(1.0), 중립(0.5), 불일치(0.1)
        let alignmentWeight = 1.0;
        let alignmentStatus = 'none';
        let anomalyChange = null;

        if (selectedCluster) {
            anomalyChange = selectedCluster.representative.change_percent || 0;
        } else if (item.anomaly_id) {
            const sourceAnomaly = anomalyById.get(item.anomaly_id);
            if (sourceAnomaly) {
                anomalyChange = sourceAnomaly.change_percent || 0;
            }
        }

        if (anomalyChange !== null) {
            const sentimentLabel = (absa.label || "").toLowerCase();
            
            if (sentimentLabel === 'neutral' || !sentimentLabel) {
                alignmentWeight = 0.5;
                alignmentStatus = 'neutral';
            } else {
                const isUpward = anomalyChange >= 0;
                const isPositiveNews = sentimentLabel === 'positive';
                const isNegativeNews = sentimentLabel === 'negative';

                if ((isUpward && isPositiveNews) || (!isUpward && isNegativeNews)) {
                    alignmentWeight = 1.0;
                    alignmentStatus = 'aligned';
                } else if ((isUpward && isNegativeNews) || (!isUpward && isPositiveNews)) {
                    alignmentWeight = 0.1;
                    alignmentStatus = 'opposite';
                }
            }
        }

        // 4. 종합 점수 (Impact Score) 계산
        const W_NLI = 0.4;
        const W_SENT = 0.6;
        const combinedScore = (entailmentScore * W_NLI) + (sentimentScore * W_SENT * alignmentWeight);

        return {
            ...item,
            _entailmentScore: entailmentScore,
            _combinedScore: Math.min(1.0, combinedScore),
            _alignmentStatus: alignmentStatus
        };
    });

    // 상태(DONE > Others > DROPPED) 및 종합 점수 기반 정렬 적용
    allItems.sort((a, b) => {
        const getPriority = (status) => {
            const s = (status || "").toUpperCase();
            if (s === "DONE") return 0;
            if (s.includes("DROPPED")) return 2;
            return 1;
        };

        const pA = getPriority(a.status);
        const pB = getPriority(b.status);

        if (pA !== pB) return pA - pB;
        return (b._combinedScore || 0) - (a._combinedScore || 0);
    });

    return (
        <div className="news-container" style={{ width: newsWidth, height: newsHeight }}>
            {selectedCluster && (
                <div style={{ 
                    padding: '10px', 
                    marginBottom: '15px', 
                    display: 'flex', 
                    alignItems: 'center',
                    gap: '10px'
                }}>
                    <button 
                        onClick={() => setSelectedCluster(null)}
                        style={{
                            background: '#333',
                            color: '#fff',
                            border: 'none',
                            padding: '6px 12px',
                            borderRadius: '4px',
                            cursor: 'pointer',
                            fontSize: '13px',
                            display: 'flex',
                            alignItems: 'center',
                            gap: '5px'
                        }}
                    >
                        <span>←</span> 뒤로가기
                    </button>
                    <span style={{
                        fontSize: '13px',
                        color: '#ddd',
                        background: '#1f1f1f',
                        padding: '5px 10px',
                        borderRadius: '4px',
                        border: '1px solid #333',
                        display: 'flex',
                        alignItems: 'center',
                        gap: '6px'
                    }}>
                        <span style={{ opacity: 0.7 }}>🕒</span>
                        <span>{formatClusterTime(selectedCluster)}</span>
                    </span>
                </div>
            )}

            {(!allItems || allItems.length === 0) ? (
                <div style={{ color: '#666', textAlign: 'center', marginTop: '50px' }}>
                    수집된 뉴스가 없습니다.
                </div>
            ) : (
                allItems.map((item) => {
                    const status = item.status || "COLLECTED";
                    const nli = item.nli_result || {};
                    const absa = item.absa_result || {};
                    const meta = item.metadata || {};
                    const stats = meta.processing_stats || {};
                    const sentiment = getSentimentConfig(absa.label);

                    return (
                        <div key={item.news_id} className={`news-card ${item._live ? 'news-card-live' : ''}`}>
                            <div className="news-header">
                                <h4 className="news-title">{item.title}</h4>
                                <span className={`status-badge ${getStatusClass(status)}`}>
                                    {status}
                                </span>
                            </div>
                            
                            <p className="news-content">{item.content}</p>
                            
                            <div className="news-footer">
                                <div className="analysis-results">
                                    {((item.status || "").toUpperCase() === "DONE" || (item.status || "").toUpperCase().includes("DROPPED") || item._combinedScore > 0) && (
                                        <div className="analysis-badge">
                                            <span style={{opacity: 0.7}}>Impact:</span>
                                            <span style={{fontWeight: 'bold', color: getImpactColor(item._combinedScore)}}>
                                                {(item._combinedScore * 100).toFixed(0)}
                                            </span>
                                        </div>
                                    )}

                                    {nli.label && (
                                        <div className="analysis-badge">
                                            <span style={{opacity: 0.7}}>Relevance:</span>
                                            <span style={{fontWeight: 'bold', color: item._entailmentScore >= 0.5 ? '#34d399' : '#f87171'}}>
                                                {(item._entailmentScore * 100).toFixed(0)}%
                                            </span>
                                        </div>
                                    )}
                                    
                                    {absa.label && (
                                        <div className={`analysis-badge ${sentiment.class}`}>
                                            <span>{sentiment.icon}</span>
                                            <span>{sentiment.text}</span>
                                            <span style={{fontSize: '10px', opacity: 0.8}}>
                                                ({(absa.score * 100).toFixed(0)}%)
                                            </span>
                                        </div>
                                    )}
                                </div>

                                <div className="processing-stats">
                                    {stats.news_duration && (
                                        <div className="stat-item">⏱️ Summary: {stats.news_duration}s</div>
                                    )}
                                    {stats.nli_duration && (
                                        <div className="stat-item">🔍 NLI: {stats.nli_duration}s</div>
                                    )}
                                    {stats.absa_duration && (
                                        <div className="stat-item">🧠 ABSA: {stats.absa_duration}s</div>
                                    )}
                                </div>

                                <div className="news-meta">
                                    <span>{meta.source || item.source || "Unknown Source"}</span>
                                    <span>{(meta.timestamp || item.published_at) ? new Date(meta.timestamp || item.published_at).toLocaleDateString() : ""}</span>
                                    {item.summary_model && <span>{item.summary_model}</span>}
                                    {(meta.url || item.url) && (
                                        <a href={meta.url || item.url} target="_blank" rel="noopener noreferrer" style={{color: '#23a6d5', textDecoration: 'none'}}>
                                            Link ↗
                                        </a>
                                    )}
                                </div>
                            </div>
                        </div>
                    );
                })
            )}
        </div>
    );
}

export default News;
