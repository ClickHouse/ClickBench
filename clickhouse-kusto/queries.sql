hits | count
hits | where AdvEngineID != 0 | count
hits | summarize sum(AdvEngineID), count(), avg(ResolutionWidth)
hits | summarize avg(UserID)
hits | summarize uniqExact(UserID)
hits | summarize uniqExact(SearchPhrase)
hits | summarize min(EventDate), max(EventDate)
hits | where AdvEngineID != 0 | summarize c = count() by AdvEngineID | sort by c desc
hits | summarize u = uniqExact(UserID) by RegionID | top 10 by u desc
hits | summarize sum(AdvEngineID), c = count(), avg(ResolutionWidth), uniqExact(UserID) by RegionID | top 10 by c desc
hits | where MobilePhoneModel != '' | summarize u = uniqExact(UserID) by MobilePhoneModel | top 10 by u desc
hits | where MobilePhoneModel != '' | summarize u = uniqExact(UserID) by MobilePhone, MobilePhoneModel | top 10 by u desc
hits | where SearchPhrase != '' | summarize c = count() by SearchPhrase | top 10 by c desc
hits | where SearchPhrase != '' | summarize u = uniqExact(UserID) by SearchPhrase | top 10 by u desc
hits | where SearchPhrase != '' | summarize c = count() by SearchEngineID, SearchPhrase | top 10 by c desc
hits | summarize c = count() by UserID | top 10 by c desc
hits | summarize c = count() by UserID, SearchPhrase | top 10 by c desc
hits | summarize c = count() by UserID, SearchPhrase | take 10
hits | summarize c = count() by UserID, m = datetime_part('minute', EventTime), SearchPhrase | top 10 by c desc
hits | where UserID == 435090932899640449 | project UserID
hits | where URL contains_cs 'google' | count
hits | where URL contains_cs 'google' and SearchPhrase != '' | summarize min(URL), c = count() by SearchPhrase | top 10 by c desc
hits | where Title contains_cs 'Google' and URL !contains_cs '.google.' and SearchPhrase != '' | summarize min(URL), min(Title), c = count(), uniqExact(UserID) by SearchPhrase | top 10 by c desc
hits | where URL contains_cs 'google' | top 10 by EventTime asc
hits | where SearchPhrase != '' | top 10 by EventTime asc | project SearchPhrase
hits | where SearchPhrase != '' | top 10 by SearchPhrase asc | project SearchPhrase
hits | where SearchPhrase != '' | top 10 by EventTime asc, SearchPhrase asc | project SearchPhrase
hits | where URL != '' | summarize l = avg(string_size(URL)), c = count() by CounterID | where c > 100000 | top 25 by l desc
hits | where Referer != '' | summarize l = avg(string_size(Referer)), c = count(), min(Referer) by k = replace_regex(Referer, @'^https?://(?:www\.)?([^/]+)/.*$', @'\1') | where c > 100000 | top 25 by l desc
hits | summarize s0 = sum(ResolutionWidth), s1 = sum(ResolutionWidth + 1), s2 = sum(ResolutionWidth + 2), s3 = sum(ResolutionWidth + 3), s4 = sum(ResolutionWidth + 4), s5 = sum(ResolutionWidth + 5), s6 = sum(ResolutionWidth + 6), s7 = sum(ResolutionWidth + 7), s8 = sum(ResolutionWidth + 8), s9 = sum(ResolutionWidth + 9), s10 = sum(ResolutionWidth + 10), s11 = sum(ResolutionWidth + 11), s12 = sum(ResolutionWidth + 12), s13 = sum(ResolutionWidth + 13), s14 = sum(ResolutionWidth + 14), s15 = sum(ResolutionWidth + 15), s16 = sum(ResolutionWidth + 16), s17 = sum(ResolutionWidth + 17), s18 = sum(ResolutionWidth + 18), s19 = sum(ResolutionWidth + 19), s20 = sum(ResolutionWidth + 20), s21 = sum(ResolutionWidth + 21), s22 = sum(ResolutionWidth + 22), s23 = sum(ResolutionWidth + 23), s24 = sum(ResolutionWidth + 24), s25 = sum(ResolutionWidth + 25), s26 = sum(ResolutionWidth + 26), s27 = sum(ResolutionWidth + 27), s28 = sum(ResolutionWidth + 28), s29 = sum(ResolutionWidth + 29), s30 = sum(ResolutionWidth + 30), s31 = sum(ResolutionWidth + 31), s32 = sum(ResolutionWidth + 32), s33 = sum(ResolutionWidth + 33), s34 = sum(ResolutionWidth + 34), s35 = sum(ResolutionWidth + 35), s36 = sum(ResolutionWidth + 36), s37 = sum(ResolutionWidth + 37), s38 = sum(ResolutionWidth + 38), s39 = sum(ResolutionWidth + 39), s40 = sum(ResolutionWidth + 40), s41 = sum(ResolutionWidth + 41), s42 = sum(ResolutionWidth + 42), s43 = sum(ResolutionWidth + 43), s44 = sum(ResolutionWidth + 44), s45 = sum(ResolutionWidth + 45), s46 = sum(ResolutionWidth + 46), s47 = sum(ResolutionWidth + 47), s48 = sum(ResolutionWidth + 48), s49 = sum(ResolutionWidth + 49), s50 = sum(ResolutionWidth + 50), s51 = sum(ResolutionWidth + 51), s52 = sum(ResolutionWidth + 52), s53 = sum(ResolutionWidth + 53), s54 = sum(ResolutionWidth + 54), s55 = sum(ResolutionWidth + 55), s56 = sum(ResolutionWidth + 56), s57 = sum(ResolutionWidth + 57), s58 = sum(ResolutionWidth + 58), s59 = sum(ResolutionWidth + 59), s60 = sum(ResolutionWidth + 60), s61 = sum(ResolutionWidth + 61), s62 = sum(ResolutionWidth + 62), s63 = sum(ResolutionWidth + 63), s64 = sum(ResolutionWidth + 64), s65 = sum(ResolutionWidth + 65), s66 = sum(ResolutionWidth + 66), s67 = sum(ResolutionWidth + 67), s68 = sum(ResolutionWidth + 68), s69 = sum(ResolutionWidth + 69), s70 = sum(ResolutionWidth + 70), s71 = sum(ResolutionWidth + 71), s72 = sum(ResolutionWidth + 72), s73 = sum(ResolutionWidth + 73), s74 = sum(ResolutionWidth + 74), s75 = sum(ResolutionWidth + 75), s76 = sum(ResolutionWidth + 76), s77 = sum(ResolutionWidth + 77), s78 = sum(ResolutionWidth + 78), s79 = sum(ResolutionWidth + 79), s80 = sum(ResolutionWidth + 80), s81 = sum(ResolutionWidth + 81), s82 = sum(ResolutionWidth + 82), s83 = sum(ResolutionWidth + 83), s84 = sum(ResolutionWidth + 84), s85 = sum(ResolutionWidth + 85), s86 = sum(ResolutionWidth + 86), s87 = sum(ResolutionWidth + 87), s88 = sum(ResolutionWidth + 88), s89 = sum(ResolutionWidth + 89)
hits | where SearchPhrase != '' | summarize c = count(), sum(IsRefresh), avg(ResolutionWidth) by SearchEngineID, ClientIP | top 10 by c desc
hits | where SearchPhrase != '' | summarize c = count(), sum(IsRefresh), avg(ResolutionWidth) by WatchID, ClientIP | top 10 by c desc
hits | summarize c = count(), sum(IsRefresh), avg(ResolutionWidth) by WatchID, ClientIP | top 10 by c desc
hits | summarize c = count() by URL | top 10 by c desc
hits | summarize c = count() by x = 1, URL | top 10 by c desc
hits | summarize c = count() by ClientIP, ClientIP1 = ClientIP - 1, ClientIP2 = ClientIP - 2, ClientIP3 = ClientIP - 3 | top 10 by c desc
hits | where CounterID == 62 and EventDate between (datetime(2013-07-01) .. datetime(2013-07-31)) and DontCountHits == 0 and IsRefresh == 0 and URL != '' | summarize PageViews = count() by URL | top 10 by PageViews desc
hits | where CounterID == 62 and EventDate between (datetime(2013-07-01) .. datetime(2013-07-31)) and DontCountHits == 0 and IsRefresh == 0 and Title != '' | summarize PageViews = count() by Title | top 10 by PageViews desc
hits | where CounterID == 62 and EventDate between (datetime(2013-07-01) .. datetime(2013-07-31)) and IsRefresh == 0 and IsLink != 0 and IsDownload == 0 | summarize PageViews = count() by URL | top 1010 by PageViews desc | top 10 by PageViews asc | sort by PageViews desc
hits | where CounterID == 62 and EventDate between (datetime(2013-07-01) .. datetime(2013-07-31)) and IsRefresh == 0 | summarize PageViews = count() by TraficSourceID, SearchEngineID, AdvEngineID, Src = iff(SearchEngineID == 0 and AdvEngineID == 0, Referer, ''), Dst = URL | top 1010 by PageViews desc | top 10 by PageViews asc | sort by PageViews desc
hits | where CounterID == 62 and EventDate between (datetime(2013-07-01) .. datetime(2013-07-31)) and IsRefresh == 0 and TraficSourceID in (-1, 6) and RefererHash == 3594120000172545465 | summarize PageViews = count() by URLHash, EventDate | top 110 by PageViews desc | top 10 by PageViews asc | sort by PageViews desc
hits | where CounterID == 62 and EventDate between (datetime(2013-07-01) .. datetime(2013-07-31)) and IsRefresh == 0 and DontCountHits == 0 and URLHash == 2868770270353813622 | summarize PageViews = count() by WindowClientWidth, WindowClientHeight | top 10010 by PageViews desc | top 10 by PageViews asc | sort by PageViews desc
hits | where CounterID == 62 and EventDate between (datetime(2013-07-14) .. datetime(2013-07-15)) and IsRefresh == 0 and DontCountHits == 0 | summarize PageViews = count() by M = bin(EventTime, 1m) | top 1010 by M asc | top 10 by M desc | sort by M asc
