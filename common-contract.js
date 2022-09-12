"use strict";

import { Contract } from "fabric-contract-api";

export default class CommonContract extends Contract {

    constructor(name) {
        super(name);
    }

    async readDataFromQueryString(ctx, queryString, pageSize, bookmark) {
        let queryData = [];
        const queryResponse = await ctx.stub.getQueryResultWithPagination(queryString, pageSize, bookmark);
        for await (const response of queryResponse)
            queryData.push(response.value.toString('utf8'));
        return {
            response: queryData,
            bookmark: queryResponse.metadata.bookmark
        };
    }

}