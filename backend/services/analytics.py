from datetime import datetime, timedelta
from config.database import database as db
from services.automation import IST


def report(args, cid):
    dates = {}
    for key, op in (("start","$gte"),("end","$lt")):
        if args.get(key):
            dates[op] = datetime.strptime(args[key],"%Y-%m-%d").replace(tzinfo=IST) + timedelta(days=int(key=="end"))
    if len(dates)==2 and dates["$gte"] >= dates["$lt"]:
        raise ValueError()
    filters = {"conversation_id":cid} if cid else {}
    fmt = {"day":"%Y-%m-%d","week":"%G-W%V","month":"%Y-%m","year":"%Y"}[args.get("unit","day")]
    def group(expr, chronological=False):
        return [{"$group":{"_id":expr,"count":{"$sum":1}}},
                {"$sort":{"_id":1} if chronological else {"count":-1}},{"$limit":2500 if chronological else 30}]
    def aggregate(collection, key, **facets):
        query = {**filters,key:dates or {"$type":"date"}}
        return next(collection.aggregate([{"$match":query},{"$facet":facets}],maxTimeMS=15000))
    local = {"date":"$received_at","timezone":"Asia/Kolkata"}
    hour, weekday = {"$hour":local},{"$dayOfWeek":local}
    contacts = group("$conversation_id") + [{"$lookup":{"from":"conversations","localField":"_id","foreignField":"_id","as":"contact"}},
        {"$set":{"label":{"$ifNull":[{"$first":"$contact.display_name"},{"$first":"$contact.conversation_name"}]}}},{"$unset":"contact"}]
    data = aggregate(db.messages,"received_at",direction=group({"$ifNull":["$direction","incoming"]}),
        trend=group({"$dateToString":{**local,"format":fmt}},True),contacts=contacts,
        hour=group(hour,True),weekday=group(weekday,True),heat=group({"day":weekday,"hour":hour},True),
        types=group("$message_type"),kinds=[{"$group":{"_id":"$conversation_id","n":{"$sum":1}}},
        {"$lookup":{"from":"conversations","localField":"_id","foreignField":"_id","as":"c"}},
        {"$group":{"_id":{"$first":"$c.conversation_type"},"count":{"$sum":"$n"}}}])
    data.update(aggregate(db.message_analysis,"analysis_timestamp",topics=group("$analysis.category"),formality=group("$analysis.formality"),priority=group("$analysis.priority")))
    data.update(aggregate(db.reply_drafts,"created_at",decisions=group("$approval_status"),dispatch=group("$delivery_status")))
    for point in data["trend"]:
        point["_id"] = "Y" + point["_id"]
    data["performance"] = list(db.analysis_batches.aggregate([
        {"$match":{**filters,"created_at":dates or {"$type":"date"}}},
        {"$group":{"_id":"$status","count":{"$sum":1},
                   "inference":{"$avg":{"$cond":[{"$gt":["$metrics.llm_inference_seconds",0]},"$metrics.llm_inference_seconds",None]}},
                   "wait":{"$avg":"$metrics.queue_wait_seconds"},"processing":{"$avg":"$metrics.total_processing_seconds"}}}
    ]))
    # First recorded outgoing immediately after an incoming, within a conversation.
    data["response"] = list(db.messages.aggregate([
        {"$match":{**filters,"received_at":dates or {"$type":"date"}}},
        {"$setWindowFields":{"partitionBy":"$conversation_id","sortBy":{"received_at":1,"_id":1},
            "output":{"previous":{"$shift":{"output":"$received_at","by":-1}},
                      "prior_direction":{"$shift":{"output":{"$ifNull":["$direction","incoming"]},"by":-1}}}}},
        {"$match":{"direction":"outgoing","prior_direction":"incoming"}},
        {"$group":{"_id":None,"count":{"$sum":1},"seconds":{"$avg":{"$divide":[{"$subtract":["$received_at","$previous"]},1000]}}}}
    ],allowDiskUse=True,maxTimeMS=20000))
    return data

