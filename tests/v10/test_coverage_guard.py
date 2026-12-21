from app.core.v10.coverage_guard import assess_coverage
legs = ["N->S","S->N","W->E","E->W"]
traffic = [dict(zone_in=a[0],zone_out="_"+a[-1],detections=[{"millis":i*60000}])
           for a in legs for i in range(8)]
def test_balanced():
    assert assess_coverage(traffic,120,[legs])["status"]=="REVIEW"
def test_missing():
    assert assess_coverage(traffic,120,[legs[1:]])["weak_or_absent"]==legs[:1]
def test_sparse():
    for data in ([],traffic[:8],traffic*0):
        assert assess_coverage(data,120,[legs])["status"]=="INSUFFICIENT"
def test_short():
    assert assess_coverage(traffic,300,[legs])["status"]=="INSUFFICIENT"
