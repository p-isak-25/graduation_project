import React, { useEffect, useRef, useCallback } from 'react';
import { createChart, ColorType } from 'lightweight-charts';

const HISTORY_LOAD_THRESHOLD = 30;
const MAX_MARKER_TIME_DISTANCE_SECONDS = 5 * 60;

const Chart = ({ prices, clusteredAnomalies, selectedCluster, setSelectedCluster, symbol, chartWidth, chartHeight, newsItems, onLoadMore }) => {

    const chartContainerRef = useRef();
    const chartRef = useRef(null);
    const lineSeriesRef = useRef(null);
    const hasRenderedDataRef = useRef(false);
    const renderedSymbolRef = useRef(null);

    const prevPricesLengthRef = useRef(0);
    const lastPriceTimeRef = useRef(null);
    const priceDataRef = useRef({ times: [], map: new Map() });

    // 이벤트 핸들러에서 최신 props를 참조하기 위한 refs
    const clusteredAnomaliesRef = useRef(clusteredAnomalies);
    const selectedClusterRef = useRef(selectedCluster);
    const newsItemsRef = useRef(newsItems);
    const onLoadMoreRef = useRef(onLoadMore);
    const setSelectedClusterRef = useRef(setSelectedCluster);

    // refs 동기화
    clusteredAnomaliesRef.current = clusteredAnomalies;
    selectedClusterRef.current = selectedCluster;
    newsItemsRef.current = newsItems;
    onLoadMoreRef.current = onLoadMore;
    setSelectedClusterRef.current = setSelectedCluster;

    // ──────────────────────────────────────────────
    // Effect 1: 차트 인스턴스 생성/소멸 (symbol 변경 시에만)
    // ──────────────────────────────────────────────
    useEffect(() => {
        if (!chartContainerRef.current) return;

        const chart = createChart(chartContainerRef.current, {
            layout: {
                background: { type: ColorType.Solid, color: 'black' },
                textColor: '#ececec',
            },
            grid: {
                vertLines: { color: '#444' },
                horzLines: { color: '#444' },
            },
            autoSize: true,
            handleScroll: true,
            handleScale: true,
        });

        const lineSeries = chart.addLineSeries({
            color: '#23d5ab',
            lineWidth: 2,
            crosshairMarkerVisible: false,
            crosshairMarkerRadius: 4,
            priceLineVisible: true,
            lastValueVisible: true,
        });

        chartRef.current = chart;
        lineSeriesRef.current = lineSeries;
        hasRenderedDataRef.current = false;

        // 심볼 변경 추적
        renderedSymbolRef.current = symbol;

        return () => {
            chartRef.current = null;
            lineSeriesRef.current = null;
            chart.remove();
        };
    }, [symbol]);

    // ──────────────────────────────────────────────
    // Effect 2: 데이터 업데이트 (prices 변경 시 차트 재생성 없이 setData만 호출)
    // ──────────────────────────────────────────────
    useEffect(() => {
        const chart = chartRef.current;
        const lineSeries = lineSeriesRef.current;
        if (!chart || !lineSeries || !prices) return;

        const isSingleTick = prices.length === prevPricesLengthRef.current + 1;

        if (isSingleTick && prices.length > 0) {
            const latest = prices[prices.length - 1];
            if (latest.price != null) {
                const timeInSeconds = Math.floor(new Date(latest.timestamp).getTime() / 1000);
                if (lastPriceTimeRef.current !== null && timeInSeconds >= lastPriceTimeRef.current) {
                    lineSeries.update({ time: timeInSeconds, value: latest.price });
                    lastPriceTimeRef.current = timeInSeconds;
                    prevPricesLengthRef.current = prices.length;
                    
                    priceDataRef.current.map.set(timeInSeconds, latest.price);
                    if (priceDataRef.current.times.length === 0 || priceDataRef.current.times[priceDataRef.current.times.length - 1] !== timeInSeconds) {
                        priceDataRef.current.times.push(timeInSeconds);
                    }
                    return;
                }
            }
        }

        // 전체 교체: 가격 데이터를 시간순 정렬
        const sortedPrices = [...prices]
            .filter(p => p.price != null)
            .sort((a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime());

        const uniqueDataMap = new Map();
        sortedPrices.forEach(p => {
            const timeInSeconds = Math.floor(new Date(p.timestamp).getTime() / 1000);
            uniqueDataMap.set(timeInSeconds, p.price);
        });

        const uniqueData = Array.from(uniqueDataMap.entries())
            .map(([time, value]) => ({ time, value }))
            .sort((a, b) => a.time - b.time);

        lineSeries.setData(uniqueData);
        
        prevPricesLengthRef.current = prices.length;
        lastPriceTimeRef.current = uniqueData.length > 0 ? uniqueData[uniqueData.length - 1].time : null;
        
        priceDataRef.current = {
            times: uniqueData.map(p => p.time),
            map: new Map(uniqueDataMap)
        };

        if (uniqueData.length === 0) {
            hasRenderedDataRef.current = false;
        } else if (!hasRenderedDataRef.current) {
            chart.timeScale().fitContent();
            hasRenderedDataRef.current = true;
        }
    }, [prices]);

    // ──────────────────────────────────────────────
    // Effect 3: 마커 업데이트 + 인터랙션 핸들러
    // ──────────────────────────────────────────────
    useEffect(() => {
        const chart = chartRef.current;
        const lineSeries = lineSeriesRef.current;
        if (!chart || !lineSeries) return;

        const markerTimeByAnomalyId = new Map();

        const getMarkerTime = (anomaly) => {
            const key = anomaly.anomaly_id || anomaly.event_time;
            if (markerTimeByAnomalyId.has(key)) return markerTimeByAnomalyId.get(key);

            const eventTime = Math.floor(new Date(anomaly.event_time).getTime() / 1000);
            const priceTimes = priceDataRef.current.times;
            let low = 0;
            let high = priceTimes.length;

            while (low < high) {
                const middle = Math.floor((low + high) / 2);
                if (priceTimes[middle] < eventTime) low = middle + 1;
                else high = middle;
            }

            const candidates = [priceTimes[low - 1], priceTimes[low]].filter(time => time != null);
            const markerTime = candidates.reduce((closest, time) => (
                closest == null || Math.abs(time - eventTime) < Math.abs(closest - eventTime) ? time : closest
            ), null);
            const resolvedTime = markerTime != null && Math.abs(markerTime - eventTime) <= MAX_MARKER_TIME_DISTANCE_SECONDS
                ? markerTime
                : null;

            markerTimeByAnomalyId.set(key, resolvedTime);
            return resolvedTime;
        };

        // 유효 클러스터 판별 캐싱 (클릭/호버 필터링에 사용)
        const effectiveClusterIds = new Set();
        (clusteredAnomalies || []).forEach(cluster => {
            const { representative } = cluster;
            const start = new Date(cluster.startTime).getTime() - 20 * 60 * 1000;
            const end = new Date(cluster.endTime).getTime() + 20 * 60 * 1000;
            const isEffective = (newsItems || []).some(news => {
                const ts = new Date(news.metadata?.timestamp || news.published_at).getTime();
                if (ts < start || ts > end) return false;
                if (news.status !== "DONE") return false;
                const sentiment = (news.absa_result?.label || "").toLowerCase();
                const anomalyDir = (representative.change_percent || 0) >= 0 ? "positive" : "negative";
                return sentiment === anomalyDir;
            });
            if (isEffective) effectiveClusterIds.add(representative.anomaly_id);
        });

        // 마커 생성 및 업데이트 함수
        const updateMarkers = (hoveredId = null) => {
            const markers = [];
            (clusteredAnomalies || []).forEach(cluster => {
                const { representative, members } = cluster;
                const isEffective = effectiveClusterIds.has(representative.anomaly_id);
                const isSelected = isEffective && selectedCluster && selectedCluster.representative.anomaly_id === representative.anomaly_id;
                const isHovered = isEffective && hoveredId === representative.anomaly_id;

                // 1. 대표 데이터 표시
                const representativeTime = getMarkerTime(representative);
                if (representativeTime != null) {
                    markers.push({
                        time: representativeTime,
                        position: 'aboveBar',
                        color: isSelected ? '#FFFFFF' : (isEffective ? '#FF9800' : '#FFFF00'),
                        shape: 'circle',
                        size: isEffective
                            ? ((isSelected || isHovered) ? 3 : 2)
                            : 1, // 노란 원: 고정 크기, 호버/선택 반응 없음
                    });
                }

                // 2. 다른 지점들 표시 (작은 빨간색 점) - 필요 시 아래 블록 주석 해제하여 복구 가능
                /*
                members.forEach(m => {
                    if (m.anomaly_id === representative.anomaly_id) return;
                    const memberTime = getMarkerTime(m);
                    if (memberTime != null) {
                        markers.push({
                            time: memberTime,
                            position: 'aboveBar',
                            color: '#EF4444',
                            shape: 'circle',
                            size: 1,
                        });
                    }
                });
                */
            });

            markers.sort((a, b) => a.time - b.time);
            lineSeries.setMarkers(markers);
        };

        // 초기 마커 설정
        updateMarkers();

        // 호버 상태 추적용 변수
        let lastHoveredId = null;

        // 가장 가까운 유효 클러스터를 찾는 헬퍼 함수 (2D 거리 기반, 비유효 클러스터 제외)
        const findClosestCluster = (clickX, clickY) => {
            const timeScale = chart.timeScale();
            let minDistance = Infinity;
            let foundCluster = null;
            const HIT_RADIUS = 30;

            for (const cluster of (clusteredAnomalies || [])) {
                // 비유효(노란 원) 클러스터는 클릭/호버 대상에서 제외
                if (!effectiveClusterIds.has(cluster.representative.anomaly_id)) continue;

                const allPoints = cluster.members;
                for (const p of allPoints) {
                    const ts = getMarkerTime(p);
                    if (ts == null) continue;
                    const markerX = timeScale.timeToCoordinate(ts);
                    if (markerX === null) continue;

                    const price = priceDataRef.current.map.get(ts);
                    if (price === undefined) continue;
                    const markerY = lineSeries.priceToCoordinate(price);
                    if (markerY === null) continue;

                    const dist = Math.sqrt(Math.pow(markerX - clickX, 2) + Math.pow(markerY - clickY, 2));

                    if (dist < HIT_RADIUS && dist < minDistance) {
                        minDistance = dist;
                        foundCluster = cluster;
                    }
                }
            }
            return foundCluster;
        };

        // 클릭 이벤트 핸들러: 2D 최단 거리 기반 선택
        const handleClick = (param) => {
            if (!param.point || !param.time) return;

            const foundCluster = findClosestCluster(param.point.x, param.point.y);

            if (foundCluster) {
                const currentSelected = selectedClusterRef.current;
                if (currentSelected && currentSelected.representative.anomaly_id === foundCluster.representative.anomaly_id) {
                    setSelectedClusterRef.current(null);
                } else {
                    setSelectedClusterRef.current(foundCluster);
                }
            }
        };
        chart.subscribeClick(handleClick);

        // 툴팁 설정
        if (document.getElementById('chartToolTip')) {
            document.getElementById('chartToolTip').remove();
        }
        const container = chartContainerRef.current;
        if (!container) return;
        const toolTip = document.createElement('div');
        toolTip.id = 'chartToolTip';
        toolTip.style.cssText = `width: 100px; height: auto; position: absolute; display: none; padding: 8px; box-sizing: border-box; font-size: 12px; text-align: left; z-index: 1000; top: 12px; left: 12px; pointer-events: none; box-shadow: 0px 0px 20px 0px rgba(255, 255, 255, 0.2); border-radius: 10px; font-family: -apple-system, BlinkMacSystemFont, 'Trebuchet MS', Roboto, Ubuntu, sans-serif; -webkit-font-smoothing: antialiased; -moz-osx-font-smoothing: grayscale;`;
        toolTip.style.background = 'black';
        toolTip.style.color = '#ececec';
        toolTip.style.borderColor = '#23d5ab';
        container.appendChild(toolTip);

        const handleCrosshairMove = (param) => {
            if (
                param.point === undefined || !param.time ||
                param.point.x < 0 || param.point.x > container.clientWidth ||
                param.point.y < 0 || param.point.y > container.clientHeight
            ) {
                toolTip.style.display = 'none';
                container.style.cursor = 'default';
                if (lastHoveredId !== null) {
                    lastHoveredId = null;
                    updateMarkers(null);
                }
            } else {
                toolTip.style.display = 'block';

                // 호버 피드백: 마커 근처일 때 커서 변경 및 마커 확장
                const hoveredCluster = findClosestCluster(param.point.x, param.point.y);
                const hoveredId = hoveredCluster ? hoveredCluster.representative.anomaly_id : null;

                container.style.cursor = hoveredCluster ? 'pointer' : 'default';

                if (hoveredId !== lastHoveredId) {
                    lastHoveredId = hoveredId;
                    updateMarkers(hoveredId);
                }

                const data = param.seriesData.get(lineSeries);
                const price = typeof data === 'undefined' ? NaN : data.value;
                const dateStr = new Date(param.time * 1000).toLocaleString();

                const priceStr = (Math.round(100 * price) / 100).toString();
                let fontSize = 24;
                if (priceStr.length > 6) {
                    fontSize = Math.max(12, 24 - (priceStr.length - 6) * 2.5);
                }

                toolTip.innerHTML = `<div style="color: #2962FF">${symbol || ''}</div>
                                     <div style="font-size: ${fontSize}px; margin: 8px 0px; color: #ececec">${priceStr}</div>
                                     <div style="color: #767676; font-size: 7px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">${dateStr}</div>`;

                // 툴팁 위치를 마우스 좌측 상단으로 하되, 화면을 벗어나지 않게 처리
                const toolTipWidth = 100;
                const toolTipHeight = 100;
                const margin = 50;

                let left = param.point.x - toolTipWidth - margin;
                if (left < 0) {
                    left = param.point.x + margin;
                }

                let top = param.point.y - toolTipHeight - margin;
                if (top < 0) {
                    top = param.point.y + margin;
                }

                toolTip.style.left = left + 'px';
                toolTip.style.top = top + 'px';
            }
        };
        chart.subscribeCrosshairMove(handleCrosshairMove);

        // 히스토리 로딩 (스크롤 감지)
        let previousLogicalRange = chart.timeScale().getVisibleLogicalRange();
        let historyLoadingEnabled = false;
        const handleVisibleLogicalRangeChange = (range) => {
            if (!range) return;

            const movingTowardOlderPrices = previousLogicalRange && range.from < previousLogicalRange.from;
            previousLogicalRange = range;
            const barsInfo = lineSeries.barsInLogicalRange(range);

            if (historyLoadingEnabled && movingTowardOlderPrices && barsInfo && barsInfo.barsBefore < HISTORY_LOAD_THRESHOLD) {
                onLoadMoreRef.current?.();
            }
        };
        chart.timeScale().subscribeVisibleLogicalRangeChange(handleVisibleLogicalRangeChange);
        const enableHistoryLoadingFrame = requestAnimationFrame(() => {
            historyLoadingEnabled = true;
        });

        return () => {
            cancelAnimationFrame(enableHistoryLoadingFrame);
            chart.timeScale().unsubscribeVisibleLogicalRangeChange(handleVisibleLogicalRangeChange);
            chart.unsubscribeClick(handleClick);
            chart.unsubscribeCrosshairMove(handleCrosshairMove);
            if (document.getElementById('chartToolTip')) {
                document.getElementById('chartToolTip').remove();
            }
        };

    }, [clusteredAnomalies, selectedCluster, symbol, newsItems]);

    return (
        <div id="chartComponent" ref={chartContainerRef} style={{ width: chartWidth, height: chartHeight, position: 'relative' }} />
    );
};

export default Chart;
