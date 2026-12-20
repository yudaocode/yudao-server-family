import { GlobalErrorCodes } from '../common/exception/service-exception.js';

/** Java GlobalErrorCodeConstants 里限流、幂等用到的两项。 */
export const TOO_MANY_REQUESTS = GlobalErrorCodes.TOO_MANY_REQUESTS;
export const REPEATED_REQUESTS = GlobalErrorCodes.REPEATED_REQUESTS;
